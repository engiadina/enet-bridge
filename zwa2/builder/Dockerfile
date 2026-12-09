FROM ghcr.io/nabucasa/silabs-firmware-builder:cf5d48af0aac8b31
# Radio configurator (.radioconf -> rail_config.c) needs numpy/scipy in an
# "ext-site-packages" folder that Simplicity Studio normally provides. The
# bundled Python 3.10 has no ssl module, so fetch cp310 wheels with another pip.
RUN (/opt/venv/bin/python -m pip --version || /opt/venv/bin/python -m ensurepip) >/dev/null 2>&1; \
    /opt/venv/bin/python -m pip install --no-cache-dir --target /opt/silabs/ext-site-packages \
      --python-version 3.10 --implementation cp --abi cp310 --only-binary=:all: \
      --platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64 \
      "numpy==1.26.4" "scipy==1.11.4"
# The bundled Python's _ctypes needs libffi.so.7 (Debian bullseye); trixie ships .so.8.
COPY libffi7.deb /tmp/libffi7.deb
RUN cd /tmp && dpkg-deb -x libffi7.deb /tmp/ffi && cp -a /tmp/ffi/usr/lib/aarch64-linux-gnu/libffi.so.7* /usr/lib/aarch64-linux-gnu/ \
 && rm -rf /tmp/ffi libffi7.deb && ldconfig
# Put the packages where the generator looks first (per SDK) and as fallback.
RUN ln -s /opt/silabs/ext-site-packages /opt/silabs/python/ext-site-packages \
 && for S in /opt/silabs/sdks/*/radio_config_generator; do \
      mkdir -p "$S/studio_pymath/ext-site-packages" && ln -s /opt/silabs/ext-site-packages "$S/studio_pymath/ext-site-packages/linux"; done
