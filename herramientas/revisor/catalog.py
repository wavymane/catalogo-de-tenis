"""Comparación local y publicación de los archivos elegidos por el usuario."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.avif'}
FORMATS = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp', 'AVIF': '.avif'}
ACTIONS = {'add': 'Añadir', 'replace': 'Reemplazar', 'delete': 'Eliminar existente', 'skip': 'Descartar nueva'}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@dataclass(eq=False)
class Photo:
    path: Path
    file_hash: str
    pixels: bytes
    extension: str
    views: np.ndarray
    palettes: np.ndarray

    @classmethod
    def read(cls, path):
        with Image.open(path) as source:
            extension = FORMATS.get(source.format)
            if not extension:
                raise ValueError(f'Formato no compatible: {path.name}')
            image = ImageOps.exif_transpose(source).convert('RGBA')
            checksum = hashlib.sha256(str(image.size).encode())
            checksum.update(image.tobytes())
            white = Image.new('RGB', image.size, 'white')
            white.paste(image, mask=image.getchannel('A'))
            thumb = white.resize((40, 40), Image.Resampling.LANCZOS)
            views, palettes = [], []
            for crop in (thumb, thumb.crop((5, 5, 35, 35))):
                rgb = np.asarray(crop.resize((24, 24)), dtype=np.float32) / 255
                views.extend([rgb, rgb[:, ::-1]])
                bins = (rgb * 3.999).astype(int)
                index = bins[..., 0] * 16 + bins[..., 1] * 4 + bins[..., 2]
                palettes.append(np.bincount(index.ravel(), minlength=64) / index.size)
            return cls(path, digest(path), checksum.digest(), extension, np.array(views), np.array(palettes))


def ranked(source, photos):
    def distance(other):
        if source.pixels == other.pixels:
            return -1.0
        # Tanto la composición (también reflejada) como los tonos deben ser parecidos.
        spatial = np.abs(source.views[::2, None] - other.views).mean(axis=(2, 3, 4)).min()
        palette = np.abs(source.palettes[:, None] - other.palettes).sum(axis=2).min() / 2
        return float(0.75 * spatial + 0.25 * palette)
    return sorted(((distance(p), p) for p in photos if p.path != source.path), key=lambda item: item[0])


def fields(path):
    parts = path.stem.split('_')
    return (parts + ['', '', ''])[:3] + [next((p[6:] for p in parts[3:] if p.startswith('color-')), '')]


def filename(values, extension):
    model, price, sizes, color = (v.strip() for v in values)
    if not model or not color or any(c in '/\\_\0' or ord(c) < 32 for c in model + color):
        raise ValueError('Indica modelo y color sin barras, saltos de línea ni guiones bajos.')
    if not re.fullmatch(r'[1-9][0-9]*', price):
        raise ValueError('El precio debe ser un entero positivo en COP, sin puntos.')
    sizes = sizes.replace(' ', '')
    for part in sizes.split(','):
        match = re.fullmatch(r'(\d{2})(?:-(\d{2}))?', part, re.ASCII)
        if not match or int(match[1]) > int(match[2] or match[1]):
            raise ValueError('Tallas no válidas. Ejemplos: 36-39 o 39,42.')
    result = f'{model}_{price}_{sizes}_color-{color}{extension}'
    if len(os.fsencode(result)) > 255:
        raise ValueError('El nombre de archivo es demasiado largo.')
    return result


@dataclass
class Decision:
    action: str
    source: Photo
    target: Photo | None = None
    name: str = ''

    def description(self):
        new = self.source.path.name
        if self.action == 'skip':
            return f'Omitir: {new}'
        if self.action == 'delete':
            return f'Eliminar: {self.target.path.name} (no subir {new})'
        if self.action == 'replace':
            return f'Reemplazar: {self.target.path.name} → {self.name}'
        return f'Añadir: {self.name}'


def commit_message(decisions):
    counts = Counter(d.action for d in decisions)
    parts = [f'{verb} {counts[action]}' for action, verb in [('add', 'add'), ('replace', 'replace'), ('delete', 'remove')] if counts[action]]
    return 'chore: update catalog photos (' + ', '.join(parts) + ')'


class Repository:
    def __init__(self, root):
        self.root = root.resolve()
        self.folder = self.root / 'public/imagenes'
        self.state = Path(self.git('rev-parse', '--absolute-git-dir')) / 'photo-review-pending.json'

    def git(self, *args):
        proc = subprocess.run(['git', '--literal-pathspecs', *args], cwd=self.root, capture_output=True,
                              text=True, errors='replace', env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
        if proc.returncode:
            raise ValueError((proc.stderr or proc.stdout).strip() or 'No se pudo ejecutar Git.')
        return proc.stdout.strip()

    def branch_check(self):
        if self.git('branch', '--show-current') != 'develop':
            raise ValueError('La publicación requiere la rama develop.')
        for marker in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply'):
            if (self.state.parent / marker).exists():
                raise ValueError('Termina la operación de Git en curso antes de publicar.')

    def plan(self, decisions):
        if self.folder.is_symlink() or self.folder.resolve() != self.folder:
            raise ValueError('La carpeta del catálogo no puede ser un enlace simbólico.')
        touched, writes = {}, {}
        for d in decisions:
            paths = set()
            if d.action in ('replace', 'delete'):
                target = d.target.path
                if target.parent != self.folder or target.is_symlink() or not target.is_file() or digest(target) != d.target.file_hash:
                    raise ValueError(f'La foto seleccionada cambió: {target.name}. Vuelve a revisar el lote.')
                paths.add(target)
            if d.action in ('replace', 'add'):
                dest = self.folder / d.name
                if dest.parent != self.folder or dest.is_symlink() or (dest.exists() and (not d.target or dest != d.target.path)):
                    raise ValueError(f'El nombre ya existe o no es válido: {d.name}. Selecciona Reemplazar o cambia el nombre.')
                if digest(d.source.path) != d.source.file_hash:
                    raise ValueError(f'Cambió la foto nueva: {d.source.path.name}. Vuelve a abrirla.')
                if d.target and dest == d.target.path and d.source.file_hash == d.target.file_hash:
                    continue
                paths.add(dest)
                writes[dest] = d.source.path
            for path in paths:
                if path in touched:
                    raise ValueError(f'Dos decisiones afectan a {path.name}. Revisa el lote.')
                touched[path] = d
        if touched:
            names = [str(p.relative_to(self.root)) for p in touched]
            status = self.git('status', '--porcelain', '--ignored', '--untracked-files=all', '--', *names)
            if status:
                raise ValueError(f'Hay cambios locales previos en archivos del lote. No se incluirán:\n{status}')
        return touched, writes

    def remote_head(self):
        result = self.git('ls-remote', '--exit-code', 'origin', 'refs/heads/develop')
        return result.split()[0]

    def push_pending(self):
        self.branch_check()
        commit = json.loads(self.state.read_text())['commit']
        if self.git('rev-parse', 'HEAD') != commit:
            raise ValueError(f'HEAD cambió desde el lote {commit[:8]}. Revisa Git antes de subirlo.')
        self.git('push', 'origin', f'{commit}:refs/heads/develop')
        self.state.unlink()
        return commit

    def publish(self, decisions, message, author, email):
        self.branch_check()
        if self.state.exists():
            raise ValueError('Hay un commit anterior pendiente de subir.')
        touched, writes = self.plan(decisions)
        if not touched:
            return None
        if not message.strip() or not author.strip() or not email.strip():
            raise ValueError('Completa el mensaje, el nombre y el correo del autor.')
        head = self.git('rev-parse', 'HEAD')
        if self.remote_head() != head:
            raise ValueError('develop y origin/develop no coinciden. Sincronízalas antes de publicar; no se subirán otros commits.')
        self.plan(decisions)
        paths = [str(p.relative_to(self.root)) for p in touched]
        with tempfile.TemporaryDirectory(dir=self.state.parent) as directory:
            backup = Path(directory)
            originals = {p for p in touched if p.exists()}
            for p in originals:
                shutil.copy2(p, backup / p.name)
            try:
                for dest, src in writes.items():
                    with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as tmp:
                        temp = Path(tmp.name)
                    try:
                        shutil.copyfile(src, temp)
                        if digest(temp) != touched[dest].source.file_hash:
                            raise ValueError(f'La foto cambió durante la copia: {src.name}')
                        temp.chmod(0o644)
                        os.replace(temp, dest)
                    finally:
                        temp.unlink(missing_ok=True)
                for p in originals - writes.keys():
                    p.unlink()
                self.git('add', '-A', '--', *paths)
                self.git('-c', f'user.name={author}', '-c', f'user.email={email}', 'commit', '--only', '-m', message, '--', *paths)
            except Exception:
                if self.git('rev-parse', 'HEAD') == head:
                    self.git('reset', '-q', head, '--', *paths)
                    for p in touched:
                        if p in originals:
                            shutil.copy2(backup / p.name, p)
                        else:
                            p.unlink(missing_ok=True)
                raise
        commit = self.git('rev-parse', 'HEAD')
        self.state.write_text(json.dumps({'commit': commit}))
        return self.push_pending()
