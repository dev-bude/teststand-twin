# teststand-twin: simulator + test station + web UI in one image.
#   docker compose up        ->  http://localhost:8000/

# ---- build the C++ simulator --------------------------------------------------------------
FROM debian:bookworm-slim AS sim
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ cmake make ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY sim ./sim
COPY tests/golden ./tests/golden
RUN cmake -S sim -B build/sim -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
 && cmake --build build/sim --parallel

# ---- runtime -------------------------------------------------------------------------------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TESTSTAND_SIM=/app/bin/teststand-sim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY teststand ./teststand
# Editable install: the package finds web/, sequences/ and scenarios/ next to itself in /app.
RUN pip install --no-cache-dir -e .
COPY sequences ./sequences
COPY scenarios ./scenarios
COPY web ./web
COPY --from=sim /src/build/sim/teststand-sim /app/bin/teststand-sim
# Results database lives in a volume so runs survive container restarts.
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "teststand", "serve", "--host", "0.0.0.0", "--port", "8000", "--db", "/data/teststand.db"]
