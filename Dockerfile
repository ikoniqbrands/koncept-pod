# ============================================================
# Imagen de Pod de RunPod: ComfyUI + Launcher
# Base verificada en hub.docker.com/r/runpod/pytorch/tags (torch 2.8, CUDA 12.8)
# ============================================================
ARG BASE=runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04
FROM ${BASE}

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    COMFY_DIR=/workspace/ComfyUI \
    CATALOG_URL=https://raw.githubusercontent.com/ikoniqbrands/koncept-catalog/main/packages.json

RUN apt-get update && apt-get install -y --no-install-recommends \
      git wget curl aria2 ffmpeg libgl1 libglib2.0-0 procps \
    && rm -rf /var/lib/apt/lists/*

# ComfyUI queda en /opt (imagen). En el primer arranque se copia a /workspace
# para que modelos y nodos instalados sobrevivan si hay volumen persistente.
RUN git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git /opt/ComfyUI \
 && pip install -r /opt/ComfyUI/requirements.txt \
 && git clone --depth 1 https://github.com/ltdrdata/ComfyUI-Manager.git /opt/ComfyUI/custom_nodes/ComfyUI-Manager \
 && pip install -r /opt/ComfyUI/custom_nodes/ComfyUI-Manager/requirements.txt

# Launcher
COPY grabber/ /opt/grabber/
RUN pip install --ignore-installed blinker flask requests

# Workflows incluidos (opcional): se copian a ComfyUI en cada arranque
RUN mkdir -p /opt/workflows

COPY start.sh /start.sh
RUN chmod +x /start.sh

EXPOSE 3000 8188 8888
CMD ["/start.sh"]
