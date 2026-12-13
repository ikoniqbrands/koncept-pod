# Launcher – Template de RunPod

Instala stacks completos de modelos, custom nodes y workflows en ComfyUI sin buscar nada a mano.

## Cómo usarlo
1. Despliega el Pod con este template.
2. Abre el puerto **3000** (Launcher), elige un instalador y espera a que termine.
3. Si se instalaron custom nodes, pulsa **Reiniciar ComfyUI**.
4. Abre el puerto **8188** (ComfyUI). Tus workflows están en el panel de Workflows.

Puertos: 3000 Launcher · 8188 ComfyUI · 8888 JupyterLab

## Almacenamiento recomendado
- Container disk: 100–200 GB (según los paquetes)
- Volume (persistente): opcional pero recomendado, montado en `/workspace`.
  Así los modelos sobreviven si reemplazas el Pod.

## Modelos y nodos personalizados
- **Modelo personalizado:** pega un link directo, elige la carpeta y agrégalo a la cola.
- **Custom node:** pega el link de GitHub. Reinicia ComfyUI después.

## Tokens (opcional)
Variables de entorno del template: `CATALOG_URL`, `HF_TOKEN`, `CIVITAI_TOKEN`, `MEMBER_KEY`.
