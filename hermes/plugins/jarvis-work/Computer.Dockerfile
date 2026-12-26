FROM q-private-web:1
USER root
COPY office-requirements.txt /tmp/
RUN python -m pip install --no-cache-dir -r /tmp/office-requirements.txt pandas==2.3.3 matplotlib==3.10.7 pillow==12.1.1 beautifulsoup4==4.14.2
RUN ln -s "$(python -c 'import pathlib, playwright; print(pathlib.Path(playwright.__file__).parent / "driver" / "node")')" /usr/local/bin/node
ENV MPLCONFIGDIR=/tmp/mpl HOME=/tmp
USER pwuser
ENTRYPOINT ["python","-I","-B"]
