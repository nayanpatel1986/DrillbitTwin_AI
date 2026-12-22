# Builds the two Windows files the rig PC uses. From the project folder:
#   docker build -f native/Dockerfile --output runtime/native native
FROM golang:1.27-alpine AS gateway
WORKDIR /src
COPY gateway .
RUN CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -mod=vendor -trimpath -ldflags="-s -w" -o /out/drillbit_gateway.exe .

FROM rust:1-slim AS history
RUN apt-get update && apt-get install -y --no-install-recommends gcc-mingw-w64-x86-64 && rustup target add x86_64-pc-windows-gnu
WORKDIR /src
COPY history .
RUN cargo build --release --locked --target x86_64-pc-windows-gnu && mkdir /out && cp target/x86_64-pc-windows-gnu/release/drillbit_history.dll /out/

FROM scratch
COPY --from=gateway /out /
COPY --from=history /out /
