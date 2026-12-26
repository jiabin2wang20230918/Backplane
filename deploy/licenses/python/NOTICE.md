# Python in jlc-adapter/python

`jlc-adapter/python/` is a CPython runtime that only runs the order adapter
beside it (`jlc-adapter/`). It is the `install_only_stripped` build of
python-build-standalone (https://github.com/astral-sh/python-build-standalone)
for this platform. The version, release, file and sha256 are in
`jlc-adapter/python/PINNED.json`, and pinned in
`deploy/jlc-adapter-python.lock.json` in Backplane's repository.

Backplane changes no file of it. It leaves out what the adapter does not use
(pip, the test suite, Tk, IDLE, headers, manual pages) and the links, because
Backplane's updater accepts none. A signed macOS release signs the programs
and libraries again with its own certificate.

CPython is under the PSF License Agreement: `PSF-LICENSE.txt`, beside this
file. The build also contains libraries under their own licences, among them
OpenSSL (Apache-2.0), libffi (MIT), Expat (MIT), zlib, bzip2, XZ Utils and
SQLite. python-build-standalone publishes each library's name, version and
licence text with every release, in the `full` archive of the same version.
