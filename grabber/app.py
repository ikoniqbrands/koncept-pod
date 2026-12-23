"""
Launcher – instala paquetes de modelos, custom nodes y workflows en ComfyUI.
Corre en el puerto 3000 junto a ComfyUI (8188).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from queue import Queue
from urllib.parse import urlparse

import requests
from flask import Flask, jsonify, request, send_from_directory

BASE = Path(__file__).parent
COMFY_DIR = Path(os.environ.get("COMFY_DIR", "/workspace/ComfyUI"))
PORT = int(os.environ.get("GRABBER_PORT", "3000"))
PACKAGES_FILE = Path(os.environ.get("PACKAGES_FILE", BASE / "packages.json"))
RESTART_CMD = os.environ.get("COMFY_RESTART_CMD", "pkill -f 'main.py --listen'")
# Token de acceso opcional: si lo defines, la página lo pide antes de instalar.
ACCESS_KEY = os.environ.get("MEMBER_KEY", "")
BRAND = os.environ.get("BRAND_NAME", "Koncept")
AUTO_RESTART = os.environ.get("AUTO_RESTART", "1") != "0"
WORKERS = max(1, int(os.environ.get("DOWNLOAD_WORKERS", "3")))   # descargas simultáneas
# Catálogo remoto: link (https) a tu packages.json. Si está vacío se usa el archivo local.
CATALOG_URL = os.environ.get("CATALOG_URL", "").strip()
CATALOG_TTL = int(os.environ.get("CATALOG_TTL", "60"))          # segundos entre consultas
CATALOG_CACHE = Path(os.environ.get("CATALOG_CACHE", "/workspace/packages.cache.json"))

app = Flask(__name__, static_folder=str(BASE / "static"))

JOBS = {}            # id -> job dict
JOB_ORDER = []       # ids en orden de creación
QUEUE = Queue()
LOCK = threading.Lock()

MODEL_FOLDERS = [
    "checkpoints", "diffusion_models", "unet", "loras", "vae", "text_encoders",
    "clip", "clip_vision", "controlnet", "upscale_models", "embeddings",
    "vae_approx", "style_models", "ipadapter", "sams", "ultralytics",
    "ultralytics/bbox", "ultralytics/segm",
    "insightface", "audio_encoders", "model_patches", "latent_upscale_models",
]

# Tipo "amigable" -> carpeta dentro de ComfyUI/models
MODEL_TYPES = [
    {"id": "checkpoint", "label": "Checkpoint", "folder": "checkpoints"},
    {"id": "lora", "label": "LoRA", "folder": "loras"},
    {"id": "vae", "label": "VAE", "folder": "vae"},
    {"id": "diffusion_model", "label": "Diffusion model", "folder": "diffusion_models"},
    {"id": "text_encoder", "label": "Text encoder", "folder": "text_encoders"},
    {"id": "clip_vision", "label": "CLIP Vision", "folder": "clip_vision"},
    {"id": "controlnet", "label": "ControlNet", "folder": "controlnet"},
    {"id": "upscaler", "label": "Upscaler", "folder": "upscale_models"},
    {"id": "embedding", "label": "Embedding", "folder": "embeddings"},
    {"id": "face_detector", "label": "Detector de cara (Ultralytics)", "folder": "ultralytics/bbox"},
    {"id": "sam", "label": "SAM", "folder": "sams"},
]


# ----------------------------------------------------------------- utilidades
def models_dir() -> Path:
    return COMFY_DIR / "models"


def safe_dest(folder: str, filename: str) -> Path:
    """Evita escapar de ComfyUI/models con rutas raras."""
    filename = os.path.basename(filename.strip())
    if not filename:
        raise ValueError("Nombre de archivo vacío")
    parts = [p for p in re.split(r"[\\/]+", folder.strip()) if p not in ("", ".", "..")]
    dest = models_dir().joinpath(*parts) / filename
    if models_dir().resolve() not in dest.resolve().parents:
        raise ValueError("Carpeta no permitida")
    return dest


def normalize_url(raw: str) -> str:
    """Convierte links de página (HuggingFace 'blob') en links de descarga directa."""
    raw = raw.strip()
    u = urlparse(raw)
    if u.scheme not in ("http", "https"):
        raise ValueError("El link debe empezar con http:// o https://")
    host = (u.hostname or "").lower()
    if host.endswith("huggingface.co"):
        m = re.match(r"^/([^/]+/[^/]+)/blob/(.+)$", u.path)
        if m:
            return f"https://huggingface.co/{m.group(1)}/resolve/{m.group(2)}"
        if "/resolve/" not in u.path:
            raise ValueError("Pega el link del ARCHIVO de HuggingFace (termina en .safetensors, "
                             ".gguf, etc.), no el de la página del repositorio.")
        return f"https://huggingface.co{u.path}"
    if host.endswith("civitai.com") and "/api/download/" not in u.path:
        raise ValueError("En Civitai usa el link de descarga (…/api/download/models/ID), "
                         "no el de la página del modelo.")
    return raw


def auth_headers(url: str) -> dict:
    host = (urlparse(url).hostname or "").lower()
    h = {"User-Agent": "ModelGrabber/1.0"}
    if host.endswith("huggingface.co") and os.environ.get("HF_TOKEN"):
        h["Authorization"] = f"Bearer {os.environ['HF_TOKEN']}"
    elif host.endswith("civitai.com") and os.environ.get("CIVITAI_TOKEN"):
        h["Authorization"] = f"Bearer {os.environ['CIVITAI_TOKEN']}"
    return h


def filename_from_response(url: str, resp: requests.Response) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    if m:
        return os.path.basename(m.group(1))
    return os.path.basename(urlparse(url).path) or "download.bin"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------- descargas
class Fatal(Exception):
    """Error que no tiene sentido reintentar."""


def download_file(url, dest: Path, item, sha256=None, expected_size=None):
    """Descarga con reanudación, verificación de tamaño y sha256 opcional."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    headers = auth_headers(url)

    # ¿Ya existe y es válido?
    if dest.exists() and dest.stat().st_size > 0:
        if sha256:
            if sha256_of(dest).lower() == sha256.lower():
                item.update(status="listo", progress=100, detail="Ya existía (verificado)")
                return
        else:
            try:
                head = requests.head(url, headers=headers, allow_redirects=True, timeout=30)
                remote = int(head.headers.get("content-length", 0))
            except Exception:
                remote = 0
            size = expected_size or remote
            if not size or dest.stat().st_size == size:
                item.update(status="listo", progress=100, detail="Ya existía")
                return
        dest.unlink()  # corrupto o incompleto

    for attempt in range(1, 5):
        try:
            start = part.stat().st_size if part.exists() else 0
            h = dict(headers)
            if start:
                h["Range"] = f"bytes={start}-"
            with requests.get(url, headers=h, stream=True, allow_redirects=True, timeout=60) as r:
                if r.status_code == 416:      # el .part ya estaba completo
                    start = part.stat().st_size
                    total = start
                elif r.status_code in (401, 403):
                    raise Fatal(
                        f"Acceso denegado ({r.status_code}). Revisa tu token o la licencia del modelo.")
                elif r.status_code == 404:
                    raise Fatal("No se encontró el archivo (404). Revisa el link.")
                elif r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                else:
                    if r.status_code == 200 and start:   # el servidor ignoró Range
                        start = 0
                        part.unlink()
                    clen = int(r.headers.get("content-length", 0))
                    total = start + clen if clen else (expected_size or 0)
                    mode = "ab" if start else "wb"
                    done = start
                    last = 0.0
                    t0 = time.time()
                    with open(part, mode) as f:
                        for chunk in r.iter_content(1024 * 1024 * 4):
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            now = time.time()
                            if now - last > 0.5:
                                last = now
                                speed = (done - start) / max(now - t0, 0.001) / 1e6
                                pct = int(done * 100 / total) if total else 0
                                item.update(status="descargando", progress=pct,
                                            detail=f"{done/1e9:.2f}"
                                                   + (f" / {total/1e9:.2f}" if total else "")
                                                   + f" GB · {speed:.0f} MB/s")
            final = part.stat().st_size
            if total and final != total:
                raise RuntimeError(f"Archivo incompleto ({final}/{total} bytes)")
            if expected_size and final != expected_size:
                raise RuntimeError("El tamaño no coincide con el esperado")
            if sha256:
                item.update(status="verificando", detail="Verificando integridad...")
                if sha256_of(part).lower() != sha256.lower():
                    part.unlink()
                    raise Fatal("sha256 no coincide; se borró el archivo")
            part.rename(dest)
            item.update(status="listo", progress=100, detail="Descargado")
            return
        except Exception as e:  # noqa: BLE001
            item.update(status="reintentando", detail=f"Intento {attempt}/4: {e}")
            if isinstance(e, Fatal) or attempt == 4:
                raise
            time.sleep(3 * attempt)


# ---------------------------------------------------------------- custom nodes
NODE_LOCK = threading.Lock()


def install_node(repo_url: str, item):
    with NODE_LOCK:
        return _install_node(repo_url, item)


def _install_node(repo_url: str, item):
    u = urlparse(repo_url.strip())
    if u.scheme != "https" or (u.hostname or "").lower() not in ("github.com", "www.github.com"):
        raise ValueError("Solo se aceptan links https://github.com/usuario/repo")
    name = Path(u.path.rstrip("/")).name.removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise ValueError("Nombre de repositorio no válido")
    target = COMFY_DIR / "custom_nodes" / name
    clean = f"https://github.com{u.path.rstrip('/').removesuffix('.git')}.git"
    if target.exists():
        item.update(status="instalando", detail="Ya existe, actualizando...")
        subprocess.run(["git", "-C", str(target), "pull", "--ff-only"],
                       capture_output=True, text=True, timeout=300)
    else:
        item.update(status="instalando", detail="Clonando repositorio...")
        r = subprocess.run(["git", "clone", "--depth", "1", clean, str(target)],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[-300:] or "git clone falló")
    req = target / "requirements.txt"
    if req.exists():
        item.update(detail="Instalando dependencias de Python...")
        r = subprocess.run(["pip", "install", "-r", str(req)],
                           capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError("pip falló: " + r.stderr.strip()[-300:])
    installer = target / "install.py"
    if installer.exists():
        subprocess.run(["python", str(installer)], cwd=target,
                       capture_output=True, text=True, timeout=1800)
    item.update(status="listo", progress=100, detail="Instalado (reinicia ComfyUI)")
    return True


# ------------------------------------------------------------------- jobs
class Item(dict):
    def __init__(self, label, kind):
        super().__init__(label=label, kind=kind, status="en espera", progress=0, detail="")


def new_job(title, items, runner, **extra):
    job = {"id": uuid.uuid4().hex[:8], "title": title, "status": "en cola",
           "items": items, "created": time.time(), "needs_restart": False, **extra}
    with LOCK:
        JOBS[job["id"]] = job
        JOB_ORDER.append(job["id"])
    QUEUE.put((job, runner))
    return job


def worker():
    while True:
        job, runner = QUEUE.get()
        job["status"] = "en curso"
        try:
            runner(job)
        except Exception as e:  # noqa: BLE001
            job["error"] = str(e)
            for i in job["items"]:
                if i["status"] in ("en espera", "instalando"):
                    i.update(status="error", detail=str(e))
        failed = [i for i in job["items"] if i["status"] == "error"]
        job["status"] = "con errores" if failed or job.get("error") else "completo"
        with LOCK:
            busy = any(j is not job and j["status"] in ("en cola", "en curso") for j in JOBS.values())
        if job.get("needs_restart") and AUTO_RESTART and QUEUE.empty() and not busy:
            subprocess.run(RESTART_CMD, shell=True)
            job["restarted"] = True
            job["needs_restart"] = False
        QUEUE.task_done()


def run_package(job):
    pkg = job["pkg"]
    it = iter(job["items"])
    for repo in pkg.get("nodes", []):
        item = next(it)
        try:
            if install_node(repo, item):
                job["needs_restart"] = True
        except Exception as e:  # noqa: BLE001
            item.update(status="error", detail=str(e))
    for m in pkg.get("models", []):
        item = next(it)
        try:
            dest = safe_dest(m["folder"], m.get("filename") or os.path.basename(urlparse(m["url"]).path))
            download_file(m["url"], dest, item, m.get("sha256"), m.get("size"))
        except Exception as e:  # noqa: BLE001
            item.update(status="error", detail=str(e))
    for w in pkg.get("workflows", []):
        item = next(it)
        try:
            name = w.get("filename") or os.path.basename(urlparse(w["url"]).path)
            dest = COMFY_DIR / "user" / "default" / "workflows" / os.path.basename(name)
            download_file(w["url"], dest, item, w.get("sha256"))
        except Exception as e:  # noqa: BLE001
            item.update(status="error", detail=str(e))


_cat = {"data": None, "source": "local", "fetched": 0.0, "updated": "", "error": ""}


def _valid_packages(pk):
    """Revisión básica del catálogo para no romper la página con un JSON mal escrito."""
    if not isinstance(pk, list) or not pk:
        raise ValueError("El catálogo no tiene la lista 'packages'")
    seen = set()
    for p in pk:
        if not isinstance(p, dict) or not p.get("id") or not p.get("name"):
            raise ValueError("Cada paquete necesita 'id' y 'name'")
        if p["id"] in seen:
            raise ValueError(f"'id' repetido: {p['id']}")
        seen.add(p["id"])
        for m in p.get("models", []):
            if not isinstance(m, dict) or not m.get("url") or not m.get("folder"):
                raise ValueError(f"Un modelo de '{p['id']}' no tiene 'url' o 'folder'")
        for w in p.get("workflows", []):
            if not isinstance(w, dict) or not w.get("url"):
                raise ValueError(f"Un workflow de '{p['id']}' no tiene 'url'")
    return pk


def load_catalog():
    now = time.time()
    if CATALOG_URL and now - _cat["fetched"] >= CATALOG_TTL:
        _cat["fetched"] = now
        try:
            if not CATALOG_URL.startswith("https://") and not CATALOG_URL.startswith("http://127.0.0.1"):
                raise ValueError("CATALOG_URL debe ser https://")
            r = requests.get(CATALOG_URL, timeout=10,
                             headers={"Cache-Control": "no-cache", "User-Agent": "Launcher/1.0"})
            r.raise_for_status()
            data = r.json()
            pk = _valid_packages(data.get("packages"))
            _cat.update(data=pk, source="remoto", updated=str(data.get("updated", "")), error="")
            try:
                CATALOG_CACHE.parent.mkdir(parents=True, exist_ok=True)
                CATALOG_CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            _cat["error"] = str(e)[:200]
            if _cat["data"] is not None:
                _cat["source"] = "copia"            # ya había una versión buena en memoria
            else:
                try:
                    data = json.loads(CATALOG_CACHE.read_text(encoding="utf-8"))
                    _cat.update(data=_valid_packages(data.get("packages")), source="copia",
                                updated=str(data.get("updated", "")))
                except Exception:  # noqa: BLE001
                    pass
    if _cat["data"] is None:                         # último recurso: el archivo de la imagen
        with open(PACKAGES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        _cat.update(data=data.get("packages", []), source="local", updated=str(data.get("updated", "")))
    return _cat["data"]


def load_packages():
    return load_catalog()


def check_key():
    if ACCESS_KEY and request.headers.get("X-Member-Key", "") != ACCESS_KEY:
        return jsonify(error="Clave de miembro incorrecta"), 403
    return None


# -------------------------------------------------------------------- rutas
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/config")
def config():
    return jsonify(requires_key=bool(ACCESS_KEY), brand=BRAND, types=MODEL_TYPES,
                   auto_restart=AUTO_RESTART,
                   hf_token=bool(os.environ.get("HF_TOKEN")),
                   civitai_token=bool(os.environ.get("CIVITAI_TOKEN")))


@app.get("/api/packages")
def packages():
    out = []
    for p in load_packages():
        out.append({"id": p["id"], "name": p["name"], "description": p.get("description", ""),
                    "tag": p.get("tag", ""), "models": len(p.get("models", [])),
                    "nodes": len(p.get("nodes", [])), "workflows": len(p.get("workflows", [])),
                    "badge": p.get("badge", ""), "image": p.get("image", ""),
                    "total_gb": round(sum(m.get("size") or m.get("size_hint", 0) for m in p.get("models", [])) / 1e9, 1)})
    return jsonify(out)


@app.post("/api/install")
def install():
    denied = check_key()
    if denied:
        return denied
    pid = (request.json or {}).get("id")
    pkg = next((p for p in load_packages() if p["id"] == pid), None)
    if not pkg:
        return jsonify(error="Paquete no encontrado"), 404
    items = [Item(f"Nodo: {Path(urlparse(n).path).name}", "node") for n in pkg.get("nodes", [])]
    items += [Item(m.get("name") or m.get("filename") or os.path.basename(urlparse(m["url"]).path), "model")
              for m in pkg.get("models", [])]
    items += [Item(f"Workflow: {w.get('filename') or os.path.basename(urlparse(w['url']).path)}", "workflow")
              for w in pkg.get("workflows", [])]
    job = new_job(pkg["name"], items, run_package, pkg=pkg)
    return jsonify(id=job["id"])


@app.post("/api/custom-model")
def custom_model():
    denied = check_key()
    if denied:
        return denied
    d = request.json or {}
    urls = d.get("urls") or ([d["url"]] if d.get("url") else [])
    urls = [u.strip() for u in urls if u and u.strip()]
    if not urls:
        return jsonify(error="Pega al menos un link"), 400
    mtype = next((t for t in MODEL_TYPES if t["id"] == d.get("type")), None)
    folder = mtype["folder"] if mtype else d.get("folder", "")
    if folder not in MODEL_FOLDERS:
        return jsonify(error="Elige el tipo de modelo"), 400
    filename = (d.get("filename") or "").strip() if len(urls) == 1 else ""
    fixed, items = [], []
    for raw in urls:
        try:
            url = normalize_url(raw)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        fixed.append(url)
        it = Item(filename or os.path.basename(urlparse(url).path) or url[:50], "model")
        it["dest"] = f"models/{folder}"
        it["host"] = urlparse(url).netloc
        items.append(it)

    def run(job):
        for url, item in zip(fixed, items):
            try:
                name = filename or os.path.basename(urlparse(url).path)
                if not name or "." not in name:      # p.ej. Civitai: el nombre viene en la cabecera
                    with requests.get(url, headers=auth_headers(url), stream=True, timeout=30) as r:
                        name = filename_from_response(url, r)
                item["label"] = name
                download_file(url, safe_dest(folder, name), item)
            except Exception as e:  # noqa: BLE001
                item.update(status="error", detail=str(e))

    label = mtype["label"] if mtype else folder
    job = new_job(f"{label} personalizado" + ("s" if len(urls) > 1 else ""), items, run, custom=True)
    return jsonify(id=job["id"])


@app.post("/api/custom-node")
def custom_node():
    denied = check_key()
    if denied:
        return denied
    url = (request.json or {}).get("url", "").strip()
    try:
        name = Path(urlparse(url).path.rstrip("/")).name.removesuffix(".git") or url
    except Exception:
        return jsonify(error="Link no válido"), 400
    item = Item(f"Nodo: {name}", "node")

    def run(job):
        if install_node(url, item):
            job["needs_restart"] = True

    job = new_job("Nodo personalizado", [item], run)
    return jsonify(id=job["id"])


@app.post("/api/restart-comfy")
def restart_comfy():
    denied = check_key()
    if denied:
        return denied
    subprocess.run(RESTART_CMD, shell=True)
    return jsonify(ok=True)


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "favicon.ico")


@app.get("/api/jobs")
def jobs():
    with LOCK:
        out = []
        for jid in reversed(JOB_ORDER[-30:]):
            j = JOBS[jid]
            out.append({k: j[k] for k in ("id", "title", "status", "items", "needs_restart")}
                       | {"error": j.get("error", ""), "restarted": j.get("restarted", False),
                          "custom": j.get("custom", False), "pkg_id": (j.get("pkg") or {}).get("id", "")})
    return jsonify(out)


@app.get("/api/catalog-info")
def catalog_info():
    load_catalog()
    return jsonify(source=_cat["source"], updated=_cat["updated"], remote=bool(CATALOG_URL),
                   error=_cat["error"] if CATALOG_URL else "")


@app.get("/api/installed-nodes")
def installed_nodes():
    d = COMFY_DIR / "custom_nodes"
    names = sorted(p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))) if d.exists() else []
    return jsonify(names)


@app.get("/api/disk")
def disk():
    path = COMFY_DIR if COMFY_DIR.exists() else Path("/")
    u = shutil.disk_usage(path)
    return jsonify(free_gb=round(u.free / 1e9, 1), total_gb=round(u.total / 1e9, 1))


if __name__ == "__main__":
    for _ in range(WORKERS):
        threading.Thread(target=worker, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, threaded=True)
