project(
  'quick-sign',
  version: '0.1.0',
  meson_version: '>= 0.62.0',
)

python = import('python').find_installation('python3')
app_id = 'io.github.ihpled.QuickSign'

datadir = get_option('datadir')
bindir = get_option('bindir')
localedir = join_paths(get_option('prefix'), get_option('localedir'))
pkgdatadir = join_paths(get_option('prefix'), datadir, 'quick-sign')

# Allow pointing the launcher to a custom python (e.g. project .venv) via -Dpython_bin=...
python_bin = get_option('python_bin')
if python_bin == ''
  python_bin = python.full_path()
endif

launcher_conf = configuration_data()
launcher_conf.set('PYTHON', python_bin)
launcher_conf.set('PKGDATADIR', pkgdatadir)
launcher_conf.set('LOCALEDIR', localedir)

configure_file(
  input: 'data/quick-sign.in',
  output: 'quick-sign',
  configuration: launcher_conf,
  install: true,
  install_dir: bindir,
  install_mode: 'rwxr-xr-x',
)

desktop_conf = configuration_data()
desktop_conf.set('EXEC', join_paths(get_option('prefix'), bindir, 'quick-sign'))

desktop_file = configure_file(
  input: 'data/' + app_id + '.desktop.in',
  output: app_id + '.desktop',
  configuration: desktop_conf,
  install: true,
  install_dir: join_paths(datadir, 'applications'),
)

install_subdir(
  'src/quick_sign',
  install_dir: pkgdatadir,
  exclude_directories: ['__pycache__'],
)

install_data(
  'data/style.css',
  install_dir: pkgdatadir,
)

install_data(
  'data/icons/hicolor/scalable/apps/' + app_id + '.svg',
  install_dir: join_paths(datadir, 'icons/hicolor/scalable/apps'),
)

install_data(
  'data/icons/hicolor/symbolic/apps/' + app_id + '-symbolic.svg',
  install_dir: join_paths(datadir, 'icons/hicolor/symbolic/apps'),
)

metainfo_file = files('data/' + app_id + '.metainfo.xml')
install_data(
  metainfo_file,
  install_dir: join_paths(datadir, 'metainfo'),
)

subdir('po')

desktop_utils = find_program('desktop-file-validate', required: false)
if desktop_utils.found()
  test('Validate desktop file', desktop_utils, args: [desktop_file])
endif

appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
  test('Validate metainfo file', appstreamcli, args: ['validate', '--no-net', metainfo_file])
endif
