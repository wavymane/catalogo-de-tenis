#!/usr/bin/env python3
import sys
from pathlib import Path
from threading import Thread

sys.dont_write_bytecode = True
import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, Gtk
from catalog import ACTIONS, EXTENSIONS, Decision, Photo, Repository, commit_message, filename, ranked


def output_name(photo, text):
    name = text.strip()
    if any(char in '/\\' or ord(char) < 32 for char in name) or len(name.encode()) > 255:
        raise ValueError('El nombre no puede contener rutas, caracteres de control ni superar 255 bytes.')
    path = Path(name)
    expected = {'.jpg', '.jpeg'} if photo.extension == '.jpg' else {photo.extension}
    if path.suffix.lower() not in expected:
        raise ValueError(f'Conserva la extensión de la imagen ({photo.extension}).')
    parts = path.stem.split('_')
    if len(parts) < 4 or not parts[3].startswith('color-'):
        raise ValueError('Usa MODELO_PRECIO_TALLAS_color-Color, seguido de la extensión.')
    base = filename([*parts[:3], parts[3][6:]], '')
    return '_'.join([base, *parts[4:]]) + path.suffix


def description(decision):
    if decision.action == 'replace' and decision.target is decision.source:
        return f'Renombrar: {decision.source.path.name} → {decision.name}'
    return decision.description()


def row():
    return Gtk.Box(spacing=8)


def column():
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)


def button(box, title, callback):
    widget = Gtk.Button(label=title)
    widget.connect('clicked', lambda _: callback())
    box.append(widget)
    return widget


def label(box, text):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, selectable=True)
    box.append(widget)
    return widget


class Reviewer:
    def __init__(self, app):
        self.repo = Repository(Path(__file__).resolve().parents[2])
        self.win = Gtk.ApplicationWindow(application=app, title='A&V H² · Revisor de fotos')
        self.win.set_default_size(1080, 750)
        self.body = column()
        for side in ('top', 'start', 'end', 'bottom'):
            getattr(self.body, 'set_margin_' + side)(12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(self.body)
        self.win.set_child(scroll)
        self.batch, self.catalog, self.decisions = [], [], {}
        self.drafts = {}
        self.i = self.j = 0
        self.busy = False
        self.win.connect('close-request', self.close_request)
        bar = row()
        self.body.append(bar)
        self.choose = button(bar, 'Seleccionar fotos…', self.select)
        self.back = button(bar, '← Foto anterior', lambda: self.move(-1))
        self.next = button(bar, 'Foto siguiente →', lambda: self.move(1))
        self.finish = button(bar, 'Revisar y publicar…', self.summary)
        self.retry = button(bar, 'Reintentar push pendiente', lambda: self.work(self.repo.push_pending, self.done))
        self.status = label(self.body, 'Selecciona fotos nuevas o elige archivos de public/imagenes para renombrarlos.')
        self.editor = column()
        self.body.append(self.editor)
        panels = row()
        panels.set_homogeneous(True)
        self.editor.append(panels)
        self.captions, self.pictures = [], []
        for title in ['Foto seleccionada', 'Comparación']:
            panel = column()
            panels.append(panel)
            label(panel, title)
            pic = Gtk.Picture(can_shrink=True)
            pic.set_size_request(200, 255)
            pic.set_vexpand(True)
            panel.append(pic)
            self.pictures.append(pic)
            self.captions.append(label(panel, ''))
            button(panel, 'Ampliar', lambda p=pic: self.zoom(p))
        nav = row()
        self.editor.append(nav)
        self.prev_match = button(nav, '← Coincidencia anterior', lambda: self.match(-1))
        self.next_match = button(nav, 'Otra coincidencia →', lambda: self.match(1))
        label(self.editor, 'Editar nombre de archivo · MODELO_PRECIO_TALLAS_color-Color.jpg')
        self.name_entry = Gtk.Entry(hexpand=True)
        self.editor.append(self.name_entry)
        self.name_handler = self.name_entry.connect('changed', self.edit_name)
        actions = row()
        self.editor.append(actions)
        self.buttons = {key: button(actions, text, lambda k=key: self.decide(k)) for key, text in ACTIONS.items()}
        self.progress = label(self.editor, '')
        self.controls()
        self.win.present()

    def close_request(self, *_):
        if self.busy:
            return True
        if self.batch and not self.repo.state.exists():
            dialog = Gtk.AlertDialog(message='¿Cerrar y perder la revisión sin publicar?', buttons=['Volver', 'Cerrar'])
            dialog.set_cancel_button(0)
            dialog.choose(self.win, None, lambda obj, result: self.win.destroy() if obj.choose_finish(result) == 1 else None)
            return True
        return False

    def controls(self):
        pending = self.repo.state.exists()
        self.retry.set_visible(pending)
        self.choose.set_sensitive(not pending)
        self.editor.set_visible(bool(self.batch) and not pending)
        self.back.set_sensitive(not pending and self.i > 0)
        self.next.set_sensitive(not pending and self.i + 1 < len(self.batch))
        self.finish.set_sensitive(not pending and bool(self.batch) and len(self.decisions) == len(self.batch))

    def work(self, task, success):
        self.busy = True
        self.body.set_sensitive(False)
        self.status.set_text('Procesando…')

        def complete(value, error):
            self.busy = False
            self.body.set_sensitive(True)
            if error:
                self.status.set_text(error)
            else:
                success(value)
            self.controls()
            return False

        def run():
            try:
                value = task()
            except Exception as exc:
                GLib.idle_add(complete, None, str(exc))
            else:
                GLib.idle_add(complete, value, '')
        Thread(target=run, daemon=True).start()

    def select(self):
        dialog = Gtk.FileDialog(title='Fotos para añadir o renombrar', accept_label='Revisar selección')
        filt = Gtk.FileFilter()
        filt.set_name('Fotos del catálogo')
        for ext in EXTENSIONS:
            filt.add_suffix(ext[1:])
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)
        dialog.set_default_filter(filt)

        def selected(obj, result):
            try:
                files = obj.open_multiple_finish(result)
            except GLib.Error as error:
                if not error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                    self.status.set_text(f'No se pudieron seleccionar las fotos: {error.message}')
                return
            self.load([Path(f.get_path()).resolve() for f in files if f.get_path()])
        dialog.open_multiple(self.win, None, selected)

    def load(self, paths):
        def read():
            existing = {p.path for p in self.batch}
            new = []
            for path in paths:
                if path not in existing:
                    new.append(Photo.read(path))
                    existing.add(path)
            catalog = self.catalog if self.batch else [Photo.read(p) for p in sorted(self.repo.folder.iterdir())
                                                       if p.is_file() and not p.is_symlink() and p.suffix.lower() in EXTENSIONS]
            return catalog, new

        def loaded(result):
            self.catalog, new = result
            if new:
                self.i = len(self.batch)
                self.batch.extend(new)
            if self.batch:
                self.show_photo()
        self.work(read, loaded)

    def move(self, delta):
        self.i += delta
        self.show_photo()

    def show_photo(self):
        photo = self.batch[self.i]
        decision = self.decisions.get(photo.path)
        comparisons = {p.path: p for p in self.catalog + self.batch}
        self.matches = ranked(photo, comparisons.values())
        self.j = next((j for j, (_, p) in enumerate(self.matches) if decision and p is decision.target), 0)
        self.pictures[0].set_filename(str(photo.path))
        self.captions[0].set_text(photo.path.name)
        with self.name_entry.handler_block(self.name_handler):
            self.name_entry.set_text(self.drafts.get(photo.path, photo.path.name))
        existing = photo.path.parent == self.repo.folder
        self.buttons['add'].set_visible(not existing)
        self.buttons['delete'].set_visible(not existing)
        self.buttons['replace'].set_label('Renombrar archivo' if existing else ACTIONS['replace'])
        self.buttons['skip'].set_label('Dejar sin cambios' if existing else ACTIONS['skip'])
        self.match(0)
        self.status.set_text(f'Foto {self.i + 1} de {len(self.batch)} · {len(self.decisions)} revisadas. Guarda los datos eligiendo una acción.')
        self.progress.set_text(description(decision) if decision else 'Sin decisión.')
        self.controls()

    def match(self, delta):
        self.j += delta
        self.target = None
        if self.matches:
            score, other = self.matches[self.j]
            if other.path.parent == self.repo.folder:
                self.target = other
            origin = 'Catálogo' if self.target else 'Otra foto del lote'
            similarity = 'Imagen idéntica' if score == -1 else 'Parecido visual: verifica modelo y color'
            self.captions[1].set_text(f'{self.j + 1}/{len(self.matches)} · {origin} · {similarity}\n{other.path.name}')
            self.pictures[1].set_filename(str(other.path))
        else:
            self.pictures[1].set_paintable(None)
            self.captions[1].set_text('Sin otras fotos para comparar.')
        self.prev_match.set_sensitive(self.j > 0)
        self.next_match.set_sensitive(self.j + 1 < len(self.matches))
        for key in ('delete', 'replace'):
            self.buttons[key].set_sensitive(self.target is not None)
        if self.batch[self.i].path.parent == self.repo.folder:
            self.buttons['replace'].set_sensitive(True)

    def edit_name(self, entry):
        photo = self.batch[self.i]
        self.drafts[photo.path] = entry.get_text()
        self.decisions.pop(photo.path, None)
        self.progress.set_text('Nombre editado. Elige una acción para confirmar.')
        self.controls()

    def zoom(self, pic):
        if pic.get_file():
            win = Gtk.Window(title=pic.get_file().get_basename(), transient_for=self.win, modal=True)
            win.set_default_size(900, 700)
            scroll = Gtk.ScrolledWindow()
            scroll.set_child(Gtk.Picture(file=pic.get_file(), can_shrink=False))
            win.set_child(scroll)
            win.present()

    def decide(self, action):
        photo = self.batch[self.i]
        try:
            name = output_name(photo, self.name_entry.get_text()) if action in ('add', 'replace') else ''
            target = photo if photo.path.parent == self.repo.folder else self.target
            decision = Decision(action, photo, target if action in ('replace', 'delete') else None, name)
            tentative = {**self.decisions, photo.path: decision}
            self.repo.plan(tentative.values())
        except (ValueError, OSError) as exc:
            self.status.set_text(str(exc))
            return
        self.decisions = tentative
        self.i = next((i for i, p in enumerate(self.batch) if p.path not in tentative), self.i)
        self.show_photo()

    def summary(self):
        decisions = list(self.decisions.values())
        try:
            touched, _ = self.repo.plan(decisions)
        except (ValueError, OSError) as exc:
            self.status.set_text(str(exc))
            return
        win = Gtk.Window(title='Resumen del lote', transient_for=self.win, modal=True)
        win.set_default_size(800, 480)
        box = column()
        win.set_child(box)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        lines = column()
        for d in decisions:
            label(lines, description(d))
        scroll.set_child(lines)
        box.append(scroll)
        if touched:
            entries = []
            for title, initial in [('Mensaje del commit', commit_message(decisions)), ('Autor', ''), ('Correo', '')]:
                if not initial:
                    try:
                        initial = self.repo.git('config', '--get', 'user.name' if title == 'Autor' else 'user.email')
                    except ValueError:
                        pass
                label(box, title)
                entry = Gtk.Entry(text=initial)
                box.append(entry)
                entries.append(entry)

            def publish():
                args = [e.get_text() for e in entries]
                win.destroy()
                self.work(lambda: self.repo.publish(decisions, *args), self.done)
            button(box, 'Confirmar y subir a develop', publish)
        else:
            label(box, 'Sin cambios que publicar.')
            button(box, 'Finalizar lote', lambda: (win.destroy(), self.done(None)))
        button(box, 'Volver a la revisión', win.destroy)
        win.present()

    def done(self, commit):
        self.batch, self.catalog, self.decisions = [], [], {}
        self.drafts.clear()
        self.i = 0
        self.status.set_text(f'Lote publicado en develop: {commit[:10]}.' if commit else 'Lote finalizado sin cambios.')
        self.controls()


if __name__ == '__main__':
    app = Gtk.Application(application_id='co.avh2.RevisorFotos')
    def activate(application):
        if application.get_active_window():
            application.get_active_window().present()
        else:
            Reviewer(application)
    app.connect('activate', activate)
    sys.exit(app.run(sys.argv))
