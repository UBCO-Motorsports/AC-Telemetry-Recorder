"""Package an isolated CPython runtime and the Michigan setup backend."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo


def add_bytes(archive, name, data, compression=ZIP_DEFLATED):
    info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    archive.writestr(info, data, compress_type=compression, compresslevel=9)


def add_file(archive, name, source):
    add_bytes(archive, name, source.read_bytes())


def build(python, destination, direct=False):
    scripts = Path(__file__).parent
    with ZipFile(destination, 'w') as payload:
        common = ('ac_memory.py', 'michigan_position.py')
        backend = (('direct_recorder.py', 'direct_capture.py', 'direct_exports.py') if direct else
                   ('course_definition.json', 'install_telemetry.py', 'record_michigan.py',
                    'deploy_integration.py', 'prepare_integration.py'))
        for name in common + backend:
            add_file(payload, name, scripts / name)
        for name in ('python.exe', 'python3.dll', 'python313.dll', 'vcruntime140.dll',
                     'vcruntime140_1.dll', 'LICENSE.txt'):
            add_file(payload, 'python/' + name, python / name)
        for name in ('_ctypes.pyd', '_elementtree.pyd', '_hashlib.pyd', '_socket.pyd', '_uuid.pyd',
                     'libcrypto-3.dll', 'libffi-8.dll', 'pyexpat.pyd', 'select.pyd'):
            source = python / 'DLLs' / name
            if source.exists():
                add_file(payload, 'python/' + name, source)
        add_bytes(payload, 'python/python313._pth', b'python313.zip\n.\n..\n')
        library = python / 'Lib'
        standard = BytesIO()
        excluded = {'site-packages', 'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', '__pycache__'}
        with ZipFile(standard, 'w') as archive:
            for path in sorted(library.rglob('*.py')):
                relative = path.relative_to(library)
                if not excluded.intersection(relative.parts):
                    add_file(archive, relative.as_posix(), path)
        add_bytes(payload, 'python/python313.zip', standard.getvalue(), ZIP_STORED)


if __name__ == '__main__':
    build(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:] == ['direct'])

