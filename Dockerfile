# hmtrip runtime.
#
# Debian rather than Alpine because `libkitinerary-bin` — the deterministic
# extraction path — is packaged for Debian and is not a thing you want to build
# from source. That single dependency decides the base image.
FROM docker.io/library/python:3.13-slim-trixie

WORKDIR /app

# libkitinerary-bin pulls in Qt, poppler and ZXing; that is the whole of path A.
# curl is for the container healthcheck. Nothing else is installed: this image
# is reachable from the internet and every package is attack surface.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        libkitinerary-bin poppler-utils curl ca-certificates tzdata \
        libjpeg-turbo-progs \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa tesseract-ocr-ita \
        tesseract-ocr-deu tesseract-ocr-fra tesseract-ocr-rus && \
    ln -sf "$(find /usr/lib -name kitinerary-extractor -type f | head -1)" \
           /usr/local/bin/kitinerary-extractor && \
    rm -rf /var/lib/apt/lists/*

# tesseract with the languages this family actually travels in. Screenshots are
# the normal way a booking arrives from a phone, and an image is otherwise
# invisible to BOTH extraction paths — 8% of the real corpus, plus roughly ten
# PDFs that are scans with no text layer at all.
#
# libjpeg-turbo-progs is for the printable kit: both photographs in the real
# corpus are PROGRESSIVE JPEGs, which is what phones and messengers emit, and
# PDF's DCTDecode filter is baseline. `jpegtran` re-codes the entropy stream and
# leaves the DCT coefficients untouched, so a boarding-pass barcode crosses into
# the PDF without resampling or a single new artefact.
#
# poppler-utils is deliberate: `pdftotext -layout` reconstructs columns, and
# these documents are laid out in columns — "CHECK-IN 14 AUGUST" sits in a box
# beside "CHECK-OUT". The pure-Python fallback runs those together and the model
# then has to guess which date is which.

# Qt refuses to start without a UTF-8 locale and probes for a display otherwise.
ENV QT_QPA_PLATFORM=offscreen \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8 \
    XDG_CACHE_HOME=/tmp/kf6-cache \
    KITINERARY_EXTRACTOR_PATH=/usr/local/bin/kitinerary-extractor \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml ./
# aztec_code_generator: MIT, pure Python, 868 lines, no runtime dependency of
# its own (its Pillow extra is only for image output, which we do not use — the
# module matrix is drawn straight into the PDF). Every wallet pass in the real
# corpus is Aztec, and a printed boarding pass without a scannable code is a
# piece of paper with a name on it.
# cryptography: Ed25519 verification of hm-access/1 tokens (app/sso.py,
# hmkit contract/spec.md §3) — never the kit's pure-Python reference verifier.
# Installed from the lock, exact versions with hashes: `fastapi>=0.115` resolved at build
# time gave two different images from one commit on two days, and a release nobody changed
# could break (hmtree's uploads, 2026-11-05: a newer Starlette than the tested one).
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

# The version travels with the code, not with the build command: /version
# serves it and the image tag is the same number without the dots (0.8.1 ->
# :v081). A --build-arg would let the tag and the string inside the image
# disagree — hmkit guardrails.md §8b.
COPY VERSION LICENSE THIRD-PARTY.md /app/
COPY app/ ./app/
COPY tools/ ./tools/

# The reference database is COPIED, not built here. It used to be downloaded and
# assembled on every image build, which made every build depend on two upstream
# hosts being reachable and generous — and on 2026-08-17 one of them answered
# **HTTP 429 Too Many Requests** after a day of rebuilds, so nothing could be
# deployed at all. Derived data has no business being fetched at build time:
# it is ~3 MB, it changes a few times a year, and a build should not be able to
# fail because somebody else is having a bad day.
#
# Refresh it deliberately, on the host, and commit the result:
#     python3 tools/build_reference.py
COPY data/reference.sqlite /app/data/reference.sqlite

# Data and originals are bind-mounted at runtime; these exist so the image runs
# standalone for a smoke test.
RUN mkdir -p /app/data /app/storage

EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://localhost:3000/health || exit 1

CMD ["uvicorn", "app.web:app", "--host", "0.0.0.0", "--port", "3000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
