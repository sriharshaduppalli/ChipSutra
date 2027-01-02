# ChipSutra-VLSI for Cloud Run: Ollama with the model baked into the image, so a
# cold start reads weights from the image instead of pulling them.
#   --target cpu  slim image (no CUDA libraries) for the default CPU service
#   --target gpu  full upstream image for an L4 GPU service
# Build context: repository root (see deploy/gcp/cloudbuild-llm.yaml).

ARG OLLAMA_VERSION=0.40.25

FROM ollama/ollama:${OLLAMA_VERSION} AS model
ARG MODEL_TAG=3b
ARG USE_CUSTOM_GGUF=0
ENV OLLAMA_MODELS=/models
COPY models/chipsutra-vlsi/Modelfile.${MODEL_TAG} models/chipsutra-vlsi/VERSION /modelfiles/
COPY .custom.gguf /modelfiles/custom.gguf
RUN set -eu; \
    ollama serve >/tmp/ollama.log 2>&1 & pid=$!; \
    for _ in $(seq 1 60); do ollama list >/dev/null 2>&1 && break; sleep 1; done; \
    if [ "${USE_CUSTOM_GGUF}" = "1" ]; then \
      test -s /modelfiles/custom.gguf; \
      sed -i 's|^FROM[[:space:]].*|FROM /modelfiles/custom.gguf|' "/modelfiles/Modelfile.${MODEL_TAG}"; \
    else \
      base="$(sed -n 's/^FROM[[:space:]][[:space:]]*//p' "/modelfiles/Modelfile.${MODEL_TAG}" | head -n 1)"; \
      test -n "$base"; \
      ollama pull "$base"; \
    fi; \
    ollama create "chipsutra-vlsi:${MODEL_TAG}" -f "/modelfiles/Modelfile.${MODEL_TAG}"; \
    rm -f /modelfiles/custom.gguf; \
    ollama list; \
    kill "$pid"; wait "$pid" || true; \
    cp -a /usr/lib/ollama /opt/ollama-cpu; \
    find /opt/ollama-cpu -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +; \
    ls -la /opt/ollama-cpu

FROM ubuntu:24.04 AS cpu
COPY --from=model /usr/bin/ollama /usr/bin/ollama
COPY --from=model /opt/ollama-cpu /usr/lib/ollama
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin ollama
COPY --from=model --chown=10001:10001 /models /models
USER 10001
ENV HOME=/home/ollama \
    OLLAMA_HOST=0.0.0.0:8080 \
    OLLAMA_MODELS=/models \
    OLLAMA_KEEP_ALIVE=-1 \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_FLASH_ATTENTION=1 \
    OLLAMA_NO_CLOUD=1
EXPOSE 8080
ENTRYPOINT ["/usr/bin/ollama"]
CMD ["serve"]

FROM model AS gpu
ENV OLLAMA_HOST=0.0.0.0:8080 \
    OLLAMA_KEEP_ALIVE=-1 \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_FLASH_ATTENTION=1 \
    OLLAMA_NO_CLOUD=1
EXPOSE 8080
