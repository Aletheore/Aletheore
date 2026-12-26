FROM alpine:3.20
RUN curl -fsSL https://example.invalid/install.sh | sh # ruleid: dockerfile-remote-code
# ruleid-next-line: dockerfile-remote-code
ADD https://example.invalid/binary /usr/local/bin/tool
