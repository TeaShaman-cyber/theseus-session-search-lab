# Public model and base image already qualified by #412; no private data.
FROM python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d
WORKDIR /app
COPY deploy/user2/requirements.lock /app/
RUN python -m pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.lock \
 && python -m pip check
COPY LICENSE /app/licenses/Apache-2.0.txt
COPY deploy/user2/NOTICE /app/licenses/NOTICE
LABEL org.opencontainers.image.source="https://github.com/TeaShaman-cyber/theseus-session-search-lab" org.opencontainers.image.licenses="Apache-2.0"
COPY session_search/ /app/session_search/
COPY deploy/user2/gunicorn.conf.py /app/
COPY model/ /app/model/
RUN python -c "from session_search.local_user2 import verify_model; verify_model('/app/model')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 SESSION_SEARCH_LOCAL_MODEL=/app/model PYTHONDONTWRITEBYTECODE=1 HF_HOME=/tmp/huggingface
RUN groupadd --gid 65532 user2 && useradd --uid 65532 --gid 65532 --create-home --shell /usr/sbin/nologin user2
ENV HOME=/home/user2
USER 65532:65532
EXPOSE 8080
CMD ["python", "-m", "gunicorn", "--config", "/app/gunicorn.conf.py", "session_search.embedding_runtime:create_app()"]
