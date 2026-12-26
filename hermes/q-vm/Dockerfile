FROM alpine:3.23 AS guest
RUN apk add --no-cache linux-virt bash python3 nodejs xvfb xdotool xterm font-dejavu openbox kmod cpio gzip
RUN ls /boot; du -sh /lib/modules/*; find /lib/modules -name '*virtio*' | head -30
COPY init agent.py /
RUN adduser -D -u 1000 desk && chmod 755 /init && cp /boot/vmlinuz-virt /kernel && rm -rf /boot/* && \
    find . -path ./proc -prune -o -path ./sys -prune -o -path ./dev -prune -o -path ./kernel -prune -o -path ./root.gz -prune -o -print0 | cpio --null -o -H newc | gzip -1 >/root.gz
FROM alpine:3.23 AS host
RUN apk add --no-cache qemu-system-x86_64 qemu-img e2fsprogs python3
COPY --from=guest /kernel /root.gz /
COPY boot /boot/boot
COPY rpc.py /rpc.py
RUN mkdir /disk && chown 1000:1000 /disk
USER 1000:1000
ENTRYPOINT ["/bin/sh","/boot/boot"]
