FROM debian:12.12-slim@sha256:d5d3f9c23164ea16f31852f95bd5959aad1c5e854332fe00f7b3a20fcc9f635c

LABEL org.opencontainers.image.source="https://github.com/brondani/demo-creator"

# Debian's dated archive fixes package selection; the upstream editor is hash checked.
ARG DEBIAN_SNAPSHOT=20260101T000000Z
RUN rm -f /etc/apt/sources.list.d/debian.sources \
 && printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/%s/ bookworm bookworm-updates main\n' "$DEBIAN_SNAPSHOT" > /etc/apt/sources.list \
 && printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/%s/ bookworm-security main\n' "$DEBIAN_SNAPSHOT" >> /etc/apt/sources.list \
 && apt-get -o Acquire::Check-Valid-Until=false update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates curl ffmpeg fonts-dejavu-core libasound2 libatk-bridge2.0-0 libatk1.0-0 \
      libcups2 libdbus-1-3 libdrm2 libgbm1 libglib2.0-0 libgtk-3-0 \
      libnss3 libx11-xcb1 libxcomposite1 libxdamage1 libxfixes3 libxkbcommon0 \
      libxrandr2 openbox python3 python3-pip wmctrl xauth xdotool xvfb \
 && rm -rf /var/lib/apt/lists/*

ARG CODIUM_VERSION=1.105.17075
ARG CODIUM_SHA256=f9a31c44033598ebb6acb0951ad93280680cffc54d7ad78ceba04e9664022290
RUN curl -fsSL --retry 3 "https://github.com/VSCodium/vscodium/releases/download/${CODIUM_VERSION}/VSCodium-linux-x64-${CODIUM_VERSION}.tar.gz" -o /tmp/codium.tar.gz \
 && echo "${CODIUM_SHA256}  /tmp/codium.tar.gz" | sha256sum -c - \
 && mkdir -p /opt/codium \
 && tar -xzf /tmp/codium.tar.gz -C /opt/codium \
 && rm /tmp/codium.tar.gz

# Use the public English model and Alba preset from the listening comparison.
# Resolve every asset into the image so the renderer can synthesize offline.
RUN set -eu; \
    mkdir -p /opt/pocket-tts; \
    cd /opt/pocket-tts; \
    fetch() { \
        curl -fsSL --retry 3 "$1" -o "$2"; \
        printf '%s  %s\n' "$3" "$2" | sha256sum -c -; \
    }; \
    runtime=pocket-tts-3.3.0-x86_64-unknown-linux-gnu; \
    fetch "https://github.com/kyutai-labs/pocket-tts/releases/download/v4.0.0/${runtime}.tar.gz" pocket-tts.tar.gz \
        1336a77e60ce11650a5a3dc354770155a345bfa797f7a05d10bc5b1bcfe0d7e3; \
    tar -xzf pocket-tts.tar.gz --strip-components=1; \
    rm pocket-tts.tar.gz; \
    asset_base=https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve; \
    weights_revision=575d14372df89a4534bcb989870a34e77544b09f; \
    fetch "$asset_base/$weights_revision/languages/english/model.safetensors" model.safetensors \
        e106c451108e066119f070eb7cf6c9ff4a2ad93f3bf04c9914cc94c66b7a4eeb; \
    fetch "$asset_base/$weights_revision/languages/english/embeddings/alba.safetensors" alba.safetensors \
        4206b7194018c7e345e5cfd99f147caad36285df858ea153d0188c40d9f261e5; \
    fetch "$asset_base/00eac05ed3d16bdc3f6b5d598874019c34a89214/languages/english/tokenizer.json" tokenizer.json \
        f498428e1eafee50492f7be13dc9bfafcfc12e508cd0eb1b01c92ecd5d8c6687; \
    fetch https://raw.githubusercontent.com/kyutai-labs/pocket-tts/v4.0.0/pocket_tts/config/english.yaml english.yaml \
        3d6598f8dc06239fc9fe29ffa0a66f356b6ec11c7c94468ca92d5e197565bdd8; \
    sed -i -e 's|^weights_path: .*|weights_path: /opt/pocket-tts/model.safetensors|' \
        -e '/^weights_path_without_voice_cloning:/d' \
        -e 's|^    tokenizer_path: .*|    tokenizer_path: /opt/pocket-tts/tokenizer.json|' english.yaml; \
    printf '%s\n' 'Pocket TTS English model and tokenizer by Kyutai' \
        'https://huggingface.co/kyutai/pocket-tts-without-voice-cloning' \
        'Alba preset voice by Alba MacKenna' 'https://huggingface.co/kyutai/tts-voices#alba-mackenna' \
        'CC BY 4.0 (model and voice)' 'https://creativecommons.org/licenses/by/4.0/' \
        'The bundled English config uses local paths for offline inference.' > NOTICE

COPY requirements-renderer.txt /opt/demo/requirements-renderer.txt
RUN pip3 install --break-system-packages --no-cache-dir --only-binary=:all: \
      --require-hashes -r /opt/demo/requirements-renderer.txt
COPY renderer.py recording-probe.js /opt/demo/
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin demo
USER demo
# Docker Desktop can report a WSL kernel even inside this isolated Linux desktop.
ENV HOME=/home/demo DONT_PROMPT_WSL_INSTALL=1
WORKDIR /work
