# Cómo publicar tu template (paso a paso)

## 1. Define tus paquetes
Edita `grabber/packages.json`. Cada paquete es un botón en la página.
- `nodes`: links de GitHub
- `models`: `url`, `folder` (carpeta dentro de ComfyUI/models), `filename`, y opcional `sha256`/`size`
- `workflows`: `url` de tu .json (se guarda en el panel de Workflows)

Los links de huggingface.co usan `HF_TOKEN` y los de civitai.com usan `CIVITAI_TOKEN`.

## 2. Workflows en la imagen (opcional)
Todo `.json` que pongas en la carpeta `workflows/` se copia al panel de Workflows al arrancar.
Si tu comunidad es de paga, mejor déjalos fuera de la imagen y ponlos como `workflows` en un paquete.

## 3. Construye y sube la imagen
Necesitas Docker instalado y cuenta en Docker Hub:

    docker build -t TUUSUARIO/koncept-comfyui:1.0 .
    docker push TUUSUARIO/koncept-comfyui:1.0

(Alternativa sin Docker local: sube esta carpeta a GitHub y usa GitHub Actions para construir y publicar.)

## 4. Crea el template en RunPod
Manage > Templates > New Template:
- Container image: TUUSUARIO/koncept-comfyui:1.0
- Container disk: 100–200 GB
- Volume mount path: /workspace
- Expose HTTP ports: 3000, 8188, 8888
- Env vars (opcional): HF_TOKEN, CIVITAI_TOKEN, MEMBER_KEY
- Pega ahí el contenido de README_template_runpod.md

## 5. Prueba antes de compartir
Despliega un Pod con tu template, abre el puerto 3000, instala un paquete chico,
reinicia ComfyUI y confirma que todo carga.

## Si tu comunidad es de paga
Pon la variable `MEMBER_KEY` en el template. La página pedirá esa clave antes de instalar
cualquier cosa. Es una barrera sencilla, no seguridad fuerte: si el template es público,
cualquiera podría ver la imagen. Para algo más estricto, valida la clave contra tu propio servidor.

## Variables de entorno del template (todas opcionales)
- `CATALOG_URL`: link raw de tu `packages.json` en GitHub (catálogo en vivo)
- `BRAND_NAME`: nombre que aparece arriba a la izquierda en la página (por defecto "Koncept")
- `MEMBER_KEY`: clave de miembro que la página pide antes de instalar
- `HF_TOKEN` / `CIVITAI_TOKEN`: tokens para descargas que los requieren
- `AUTO_RESTART=0`: desactiva el reinicio automático de ComfyUI al terminar una instalación

Colores y tipografía: edita las variables al inicio de `grabber/static/index.html` (bloque `:root`).

## Catálogo en vivo (agregar workflows sin reconstruir la imagen)
1. Crea un repositorio en GitHub (público) y sube tu `packages.json` (usa el de la carpeta `grabber/` como base).
2. Abre el archivo en GitHub, pulsa **Raw** y copia el link. Tiene esta forma:
   `https://raw.githubusercontent.com/TUUSUARIO/TUREPO/main/packages.json`
3. En el template de RunPod agrega la variable de entorno `CATALOG_URL` con ese link.
4. Para agregar o quitar un workflow, edita el archivo en GitHub y guarda. El Launcher lo revisa cada minuto
   (GitHub puede tardar unos minutos en refrescar el link raw).

Si el link falla o el JSON queda mal escrito, el Launcher no se rompe: sigue mostrando la última versión buena
(guardada en `/workspace`) o, en su defecto, el catálogo que viene dentro de la imagen. Arriba de las tarjetas
aparece "Catálogo en vivo · actualizado [fecha]" cuando todo está bien (la fecha sale del campo `updated`).

Ojo: quien pueda editar ese archivo decide qué se instala en los Pods de tus miembros, así que protege tu cuenta de GitHub con verificación en dos pasos.
