FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY docker/requirements.txt .

RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --upgrade pip && \
    /opt/venv/bin/pip install -r requirements.txt


FROM python:3.12-slim

ARG KUBECTL_VERSION
ARG TARGETARCH=amd64

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/tmp

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      curl ca-certificates && \
    rm -rf /var/lib/apt/lists/*

RUN test -n "${KUBECTL_VERSION}" && \
    curl -fsSLo /tmp/kubectl \
      "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl" && \
    curl -fsSLo /tmp/kubectl.sha256 \
      "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl.sha256" && \
    echo "$(cat /tmp/kubectl.sha256)  /tmp/kubectl" | sha256sum --check && \
    install -m 0755 /tmp/kubectl /usr/local/bin/kubectl && \
    rm /tmp/kubectl /tmp/kubectl.sha256

COPY --from=builder /opt/venv /opt/venv

COPY agent/ /app/aiops/agent/
COPY chatbot/ /app/aiops/chatbot/
COPY dashboard/ /app/aiops/dashboard/
COPY remediation/ /app/aiops/remediation/
COPY incident_management/ /app/aiops/incident_management/
COPY webhook/ /app/aiops/webhook/

RUN mkdir -p /app/aiops/data \
             /app/aiops/reports \
             /app/aiops/config

COPY observability/ /app/aiops/observability/

USER 1000:1000

EXPOSE 8501 8089

CMD ["streamlit", "run", "aiops/dashboard/app.py", \
     "--server.address=0.0.0.0", \
     "--server.port=8501", \
     "--server.headless=true"]
