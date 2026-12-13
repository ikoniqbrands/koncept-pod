#!/bin/bash
# Arranque del Pod: prepara /workspace, lanza ComfyUI (con reinicio automatico),
# JupyterLab y el Launcher.

set -u
COMFY_DIR="${COMFY_DIR:-/workspace/ComfyUI}"
mkdir -p /workspace

# 1) Primera vez: copiar ComfyUI al volumen
if [ ! -d "$COMFY_DIR" ]; then
  echo "[start] Copiando ComfyUI a $COMFY_DIR ..."
  cp -r /opt/ComfyUI "$COMFY_DIR"
fi

# 2) Si la imagen trae ComfyUI-Manager y el volumen no, copiarlo
if [ ! -d "$COMFY_DIR/custom_nodes/ComfyUI-Manager" ] && [ -d /opt/ComfyUI/custom_nodes/ComfyUI-Manager ]; then
  cp -r /opt/ComfyUI/custom_nodes/ComfyUI-Manager "$COMFY_DIR/custom_nodes/"
fi

# 3) Workflows incluidos en la imagen
mkdir -p "$COMFY_DIR/user/default/workflows"
if [ -d /opt/workflows ] && [ "$(ls -A /opt/workflows 2>/dev/null)" ]; then
  cp -n /opt/workflows/*.json "$COMFY_DIR/user/default/workflows/" 2>/dev/null || true
fi

# 4) JupyterLab (puerto 8888, sin password; RunPod protege el acceso con su proxy)
if command -v jupyter >/dev/null 2>&1; then
  nohup jupyter lab --allow-root --no-browser --ip=0.0.0.0 --port=8888 \
    --ServerApp.token='' --ServerApp.password='' --notebook-dir=/workspace \
    > /workspace/jupyter.log 2>&1 &
fi

# 5) ComfyUI en bucle: si el Launcher lo "mata" para reiniciar, vuelve a subir solo
(
  cd "$COMFY_DIR"
  while true; do
    echo "[start] Iniciando ComfyUI..."
    python main.py --listen 0.0.0.0 --port 8188 ${COMFY_EXTRA_ARGS:-}
    echo "[start] ComfyUI se detuvo. Reiniciando en 2 s..."
    sleep 2
  done
) > /workspace/comfyui.log 2>&1 &

# 6) Launcher (puerto 3000) en primer plano
cd /opt/grabber
export COMFY_DIR
exec python app.py
