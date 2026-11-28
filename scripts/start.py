"""
Script de arranque del MineColab Panel.
Se ejecuta desde la celda única del notebook en Google Colab.
"""

import os
import sys
import time
import threading
import subprocess
import re
import shutil
import tarfile
import tempfile
import webbrowser
import urllib.request
from typing import Optional

# Agregar el path del proyecto para poder importar panel
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rich.console import Console
from rich.panel import Panel

# =============================================================================
# VARIABLES GLOBALES
# =============================================================================

console = Console()

cloudflared_process = None  # Proceso de cloudflared (global para poder detenerlo)
flask_thread = None         # Hilo de Flask
panel_url = None            # URL del panel Cloudflare

# Paths
DRIVE_MOUNT = '/content/drive/MyDrive'
MINECRAFT_DIR = os.path.join(DRIVE_MOUNT, 'minecraft')
BACKUP_DIR = os.path.join(MINECRAFT_DIR, 'backup')
BACKUP_WORLD_DIR = os.path.join(BACKUP_DIR, 'world')
BACKUP_SERVER_DIR = os.path.join(BACKUP_DIR, 'server')
LOGS_DIR = os.path.join(MINECRAFT_DIR, 'logs')

# Oracle Cloud SSH reverse tunnel (único túnel para Minecraft)
ORACLE_HOST = "64.181.171.17"
ORACLE_USER = "ubuntu"
# Buscar cualquier llave (.key o .pem) en minecraft/ — no importa el nombre exacto
_DRIVE_MC = os.path.join(DRIVE_MOUNT, 'minecraft')
_KEYS = [f for f in os.listdir(_DRIVE_MC) if f.endswith('.key') or f.endswith('.pem')] if os.path.isdir(_DRIVE_MC) else []
ORACLE_KEY_PATH = os.path.join(_DRIVE_MC, _KEYS[0]) if _KEYS else os.path.join(_DRIVE_MC, 'oracle_key.pem')
ORACLE_REMOTE_PORT = 25565
ORACLE_LOCAL_PORT = 25565
oracle_tunnel_process = None


# =============================================================================
# FUNCIONES DE VERIFICACIÓN Y PREPARACIÓN
# =============================================================================

def check_drive_mounted() -> bool:
    """
    Verifica que Google Drive está montado.
    Retorna True si /content/drive/MyDrive existe.
    """
    try:
        exists = os.path.exists(DRIVE_MOUNT)
        if not exists:
            print(f"[ERROR] Google Drive no está montado en {DRIVE_MOUNT}")
            return False
        print(f"[OK] Google Drive montado en {DRIVE_MOUNT}")
        return True
    except Exception as e:
        print(f"[ERROR] check_drive_mounted: {e}")
        return False


def create_drive_structure() -> bool:
    """
    Verifica y crea la estructura de carpetas en Drive.
    """
    try:
        dirs_to_create = [
            MINECRAFT_DIR,
            BACKUP_DIR,
            BACKUP_WORLD_DIR,
            BACKUP_SERVER_DIR,
            LOGS_DIR
        ]

        for dir_path in dirs_to_create:
            if not os.path.exists(dir_path):
                os.makedirs(dir_path, exist_ok=True)
                print(f"[OK] Creado: {dir_path}")
            else:
                print(f"[OK] Ya existe: {dir_path}")

        return True
    except Exception as e:
        print(f"[ERROR] create_drive_structure: {e}")
        return False


def check_cloudflared_installed() -> bool:
    """
    Verifica si cloudflared está instalado.
    """
    try:
        result = subprocess.run(
            ['which', 'cloudflared'],
            capture_output=True,
            text=True
        )
        return result.returncode == 0 and result.stdout.strip() != ''
    except Exception as e:
        print(f"[ERROR] check_cloudflared_installed: {e}")
        return False


def check_java_installed() -> bool:
    """
    Verifica si Java está instalado.
    """
    try:
        result = subprocess.run(
            ['java', '-version'],
            capture_output=True,
            text=True
        )
        return result.returncode == 0
    except Exception:
        return False


def install_java(java_version: str = "21") -> bool:
    """
    Instala y selecciona la versión solicitada de Java.
    """
    try:
        java_homes = [
            f'/usr/lib/jvm/java-{java_version}-openjdk-amd64',
            f'/opt/minecolab/java-{java_version}'
        ]

        def find_requested_java() -> Optional[str]:
            for home in java_homes:
                binary = os.path.join(home, 'bin', 'java')
                if not os.path.isfile(binary):
                    continue
                result = subprocess.run([binary, '-version'], capture_output=True, text=True)
                version_output = result.stderr if result.stderr else result.stdout
                match = re.search(r'version "(?:1\.)?(\d+)', version_output)
                if result.returncode == 0 and match and match.group(1) == str(java_version):
                    return binary
            return None

        java_binary = find_requested_java()
        if not java_binary:
            print(f"[INFO] Instalando Java {java_version}...")
            subprocess.run(['apt-get', 'update', '-qq'], capture_output=True, text=True)
            subprocess.run(
                ['apt-get', 'install', '-y', '-q', f'openjdk-{java_version}-jdk-headless'],
                capture_output=True,
                text=True
            )
            java_binary = find_requested_java()

        if not java_binary:
            print(f"[INFO] Java {java_version} no está disponible en apt; descargando Temurin...")
            install_root = tempfile.mkdtemp(prefix=f'minecolab_java_{java_version}_')
            archive_path = os.path.join(install_root, 'jdk.tar.gz')
            extracted_dir = os.path.join(install_root, 'extracted')
            os.makedirs(extracted_dir)
            try:
                url = (
                    f'https://api.adoptium.net/v3/binary/latest/{java_version}/ga/'
                    'linux/x64/jdk/hotspot/normal/eclipse'
                )
                download_request = urllib.request.Request(
                    url,
                    headers={'User-Agent': 'MineColab/1.0'}
                )
                with urllib.request.urlopen(download_request, timeout=300) as response:
                    with open(archive_path, 'wb') as archive_file:
                        shutil.copyfileobj(response, archive_file)
                with tarfile.open(archive_path, 'r:gz') as archive:
                    archive.extractall(extracted_dir, filter='data')
                extracted_homes = [
                    os.path.join(extracted_dir, name)
                    for name in os.listdir(extracted_dir)
                    if os.path.isdir(os.path.join(extracted_dir, name))
                ]
                if not extracted_homes:
                    raise RuntimeError(f"El archivo Temurin de Java {java_version} está vacío")
                java_home = f'/opt/minecolab/java-{java_version}'
                os.makedirs('/opt/minecolab', exist_ok=True)
                if os.path.exists(java_home):
                    shutil.rmtree(java_home)
                shutil.move(extracted_homes[0], java_home)
            finally:
                shutil.rmtree(install_root, ignore_errors=True)
            java_binary = find_requested_java()
            if not java_binary:
                print(f"[ERROR] Java {java_version} no se pudo instalar")
                return False

        java_home = os.path.dirname(os.path.dirname(java_binary))
        os.environ['JAVA_HOME'] = java_home
        os.environ['PATH'] = os.path.dirname(java_binary) + os.pathsep + os.environ.get('PATH', '')
        print(f"[OK] Java {java_version} listo: {java_binary}")
        return True

    except subprocess.CalledProcessError as e:
        print(f"[ERROR] install_java: CalledProcessError - {e}")
        return False
    except Exception as e:
        print(f"[ERROR] install_java: {e}")
        return False


def install_cloudflared() -> bool:
    """
    Instala cloudflared si no está instalado.
    Retorna True si éxito.
    """
    try:
        if check_cloudflared_installed():
            print("[OK] cloudflared ya está instalado")
            return True

        print("[INFO] Instalando cloudflared...")

        # Descargar cloudflared
        print("[INFO] Descargando cloudflared...")
        result = subprocess.run(
            ['wget', '-q', 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb'],
            capture_output=True,
            text=True,
            cwd='/tmp'
        )

        if result.returncode != 0:
            print(f"[ERROR] Error descargando cloudflared: {result.stderr}")
            return False

        print("[OK] cloudflared descargado")

        # Instalar el paquete .deb
        print("[INFO] Instalando paquete .deb...")
        result = subprocess.run(
            ['dpkg', '-i', '/tmp/cloudflared-linux-amd64.deb'],
            capture_output=True,
            text=True
        )

        if result.returncode != 0:
            print(f"[ERROR] Error instalando cloudflared: {result.stderr}")
            return False

        print("[OK] cloudflared instalado correctamente")
        return True

    except Exception as e:
        print(f"[ERROR] install_cloudflared: {e}")
        return False


# =============================================================================
# FUNCIONES DE DESCARGA DE PAPERMC
# =============================================================================

# =============================================================================
# FUNCIONES DE FLASK
# =============================================================================

def run_flask_app():
    """
    Función que corre Flask en el hilo secundario.
    Importa y ejecuta la app desde panel.app.
    """
    try:
        from panel.app import socketio
        socketio.run(
            app=None,  # Se importa dentro para evitar circular imports
            host='0.0.0.0',
            port=5000,
            debug=False,
            allow_unsafe_werkzeug=True,
            use_reloader=False  # Importante: desactivar reloader en hilo
        )
    except Exception as e:
        print(f"[ERROR] Error en Flask thread: {e}")


def start_flask_thread() -> bool:
    """
    Inicia Flask en un hilo daemon.
    Espera y verifica que responde.
    Retorna True si éxito.
    """
    global flask_thread

    try:
        print("[INFO] Iniciando Flask en hilo separado...")

        # Importar app y socketio aquí para evitar circular imports
        from panel.app import app, socketio

        def flask_runner():
            """Runner interno que usa la app importada."""
            try:
                socketio.run(
                    app,
                    host='0.0.0.0',
                    port=5000,
                    debug=False,
                    allow_unsafe_werkzeug=True,
                    use_reloader=False
                )
            except Exception as e:
                print(f"[ERROR] Flask thread error: {e}")

        # Crear y iniciar el hilo daemon
        flask_thread = threading.Thread(target=flask_runner, daemon=True)
        flask_thread.start()

        # Esperar 2 segundos para que Flask levante
        print("[INFO] Esperando a que Flask levante...")
        time.sleep(2)

        # Verificar que responde (timeout 10 segundos)
        import urllib.request
        import urllib.error

        max_attempts = 10
        for attempt in range(max_attempts):
            try:
                with urllib.request.urlopen('http://localhost:5000/api/ping', timeout=2) as response:
                    if response.status == 200:
                        print(f"[OK] Flask respondiendo en puerto 5000 (intento {attempt + 1})")
                        return True
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
                pass
            except Exception as e:
                print(f"[WARNING] Intento {attempt + 1} fallido: {e}")

            time.sleep(1)

        print("[ERROR] Flask no respondió en 10 segundos")
        return False

    except Exception as e:
        print(f"[ERROR] start_flask_thread: {e}")
        return False


# =============================================================================
# FUNCIONES DE CLOUDFLARE TUNNEL
# =============================================================================

def get_cloudflare_url(process) -> Optional[str]:
    """
    Lee stderr del proceso cloudflared.
    Extrae y retorna la URL trycloudflare.com.
    Timeout de 30 segundos, si no encuentra retorna None.
    """
    try:
        print("[INFO] Esperando URL de Cloudflare...")

        start_time = time.time()
        timeout = 30  # segundos

        # Patrón para extraer la URL
        url_pattern = re.compile(r'https://[a-zA-Z0-9-]+\.trycloudflare\.com')

        while time.time() - start_time < timeout:
            if process.stderr:
                line = process.stderr.readline()
                if line:
                    line = line.decode('utf-8', errors='ignore') if isinstance(line, bytes) else line
                    print(f"[DEBUG] cloudflared: {line.strip()}")

                    # Buscar la URL en la línea
                    match = url_pattern.search(line)
                    if match:
                        url = match.group(0)
                        print(f"[OK] URL de Cloudflare encontrada: {url}")
                        return url

            # Verificar si el proceso murió
            if process.poll() is not None:
                print("[ERROR] El proceso cloudflared terminó inesperadamente")
                return None

            time.sleep(0.5)

        print("[ERROR] Timeout de 30 segundos esperando URL de Cloudflare")
        return None

    except Exception as e:
        print(f"[ERROR] get_cloudflare_url: {e}")
        return None


def start_cloudflare_tunnel() -> Optional[str]:
    """
    Inicia el túnel Cloudflare para el panel.
    Retorna la URL del túnel o None si falla.
    """
    global cloudflared_process

    try:
        print("[INFO] Iniciando túnel Cloudflare...")

        # Comando para cloudflared
        cmd = [
            'cloudflared',
            'tunnel',
            '--url',
            'http://localhost:5000'
        ]

        # Iniciar proceso capturando stderr para leer la URL
        cloudflared_process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE
        )

        # Obtener la URL
        url = get_cloudflare_url(cloudflared_process)

        if url:
            print(f"[OK] Túnel Cloudflare iniciado: {url}")
            return url
        else:
            print("[ERROR] No se pudo obtener la URL del túnel")
            return None

    except Exception as e:
        print(f"[ERROR] start_cloudflare_tunnel: {e}")
        return None


# =============================================================================
# FUNCIONES DE TÚNEL SSH ORACLE
# =============================================================================

def start_oracle_tunnel():
    """
    Inicia túnel SSH reverso hacia Oracle Cloud VM.
    Retorna el proceso Popen o None si falla.
    """
    global oracle_tunnel_process, ORACLE_KEY_PATH

    try:
        if not os.path.exists(ORACLE_KEY_PATH):
            print(f"[INFO] Buscando llave SSH en minecraft/...")
            _found = [f for f in os.listdir(os.path.join(DRIVE_MOUNT, 'minecraft')) if f.endswith('.key') or f.endswith('.pem')] if os.path.isdir(os.path.join(DRIVE_MOUNT, 'minecraft')) else []
            if _found:
                ORACLE_KEY_PATH = os.path.join(os.path.join(DRIVE_MOUNT, 'minecraft'), _found[0])
                print(f"[INFO] Usando llave encontrada: {ORACLE_KEY_PATH}")
            else:
                print("[ERROR] No hay archivos .key ni .pem en minecraft/")
                print("[ERROR] Sube tu llave SSH (.key) a la carpeta minecraft/ en Drive")
                return None

        # Fijar permisos de la llave
        subprocess.run(['chmod', '600', ORACLE_KEY_PATH], capture_output=True)

        # Intentar limpiar el puerto remoto si hay un túnel viejo
        print(f"[INFO] Limpiando puerto remoto {ORACLE_REMOTE_PORT}...")
        subprocess.run([
            'ssh', '-i', ORACLE_KEY_PATH,
            '-o', 'StrictHostKeyChecking=accept-new',
            '-o', 'ConnectTimeout=10',
            f'{ORACLE_USER}@{ORACLE_HOST}',
            f'sudo fuser -k {ORACLE_REMOTE_PORT}/tcp 2>/dev/null; sudo pkill -f "ssh.*{ORACLE_REMOTE_PORT}" 2>/dev/null; exit 0'
        ], capture_output=True)

        print(f"[INFO] Iniciando túnel SSH hacia {ORACLE_HOST}...")

        cmd = [
            'ssh',
            '-i', ORACLE_KEY_PATH,
            '-o', 'StrictHostKeyChecking=accept-new',
            '-o', 'ServerAliveInterval=30',
            '-o', 'ServerAliveCountMax=3',
            '-o', 'Compression=yes',
            '-o', 'ExitOnForwardFailure=yes',
            '-N',
            '-R', f'{ORACLE_REMOTE_PORT}:localhost:{ORACLE_LOCAL_PORT}',
            f'{ORACLE_USER}@{ORACLE_HOST}'
        ]

        oracle_tunnel_process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )

        time.sleep(3)

        if oracle_tunnel_process.poll() is None:
            print(f"[OK] Túnel SSH Oracle activo en {ORACLE_HOST}:{ORACLE_REMOTE_PORT}")
            return oracle_tunnel_process
        else:
            stderr_out = oracle_tunnel_process.stderr.read().decode('utf-8', errors='ignore')
            print(f"[ERROR] Túnel SSH Oracle falló al iniciar: {stderr_out[:300]}")
            if 'remote port forwarding failed' in stderr_out:
                print("[AYUDA] El puerto 25565 ya está en uso en el servidor Oracle.")
                print("[AYUDA] Conéctate por SSH a Oracle y ejecuta: sudo lsof -i :25565")
                print("[AYUDA] Si hay un proceso usando el puerto, detenlo con: sudo kill <PID>")
                print("[AYUDA] Luego reinicia el túnel desde Colab.")
            oracle_tunnel_process = None
            return None

    except Exception as e:
        print(f"[ERROR] start_oracle_tunnel: {e}")
        oracle_tunnel_process = None
        return None


def keep_oracle_tunnel_alive():
    """
    Hilo daemon que monitorea y reconecta el túnel Oracle cada 60s si se cae.
    """
    while True:
        time.sleep(60)
        global oracle_tunnel_process

        if oracle_tunnel_process is None:
            continue

        if oracle_tunnel_process.poll() is not None:
            print("[WARN] Túnel Oracle caído, intentando reconectar...")
            for attempt in range(1, 4):
                print(f"[INFO] Intento {attempt}/3...")
                time.sleep(10)
                proc = start_oracle_tunnel()
                if proc is not None:
                    print("[OK] Túnel Oracle reconectado")
                    break
                print(f"[WARN] Intento {attempt} fallido")
            else:
                print("[ERROR] No se pudo reconectar el túnel Oracle después de 3 intentos")


# =============================================================================
# FUNCIÓN PRINCIPAL DE LANZAMIENTO
# =============================================================================

def launch():
    """
    Función principal que llama todo en orden.
    Manejo de errores en cada paso con mensajes claros.
    """
    global panel_url

    console.print(Panel.fit(
        "🚀 Iniciando MineColab Panel...",
        title="MineColab",
        border_style="blue"
    ))

    # Paso 1: Verificar Google Drive
    print("\n" + "=" * 60)
    print("PASO 1: Verificando Google Drive")
    print("=" * 60)

    if not check_drive_mounted():
        error_msg = (
            "❌ Google Drive no está montado.\n\n"
            "Debes montar Google Drive primero ejecutando en una celda:\n"
            "  from google.colab import drive\n"
            "  drive.mount('/content/drive')"
        )
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False

    # Paso 2: Crear estructura de carpetas
    print("\n" + "=" * 60)
    print("PASO 2: Creando estructura de carpetas")
    print("=" * 60)

    if not create_drive_structure():
        error_msg = "❌ Error creando la estructura de carpetas en Drive."
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False

    # Paso 3: Instalar cloudflared
    print("\n" + "=" * 60)
    print("PASO 3: Verificando cloudflared")
    print("=" * 60)

    if not install_cloudflared():
        error_msg = "❌ Error instalando cloudflared. Verifica tu conexión a internet."
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False

    # Paso 4: Instalar Java
    print("\n" + "=" * 60)
    print("PASO 4: Verificando Java")
    print("=" * 60)

    print("Verificando Java...")
    if not install_java("21"):
        error_msg = "❌ No se pudo instalar Java. Verifica tu conexión a internet."
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False
    try:
        from panel.drive import get_active_server, get_server_config
        active_server = get_active_server()
        if active_server:
            java_config = get_server_config(active_server).get('java', {})
            required_java = int(java_config.get('required_version', 21))
            if required_java > 21 and not install_java(str(required_java)):
                error_msg = (
                    f"❌ Este servidor requiere Java {required_java}, "
                    "pero no se pudo instalar."
                )
                console.print(Panel(error_msg, title="ERROR", border_style="red"))
                return False
    except (TypeError, ValueError) as e:
        print(f"[WARNING] No se pudo leer la versión Java requerida: {e}")
    print("Java listo.")

    # Paso 5: Iniciar Flask
    print("\n" + "=" * 60)
    print("PASO 5: Iniciando Flask")
    print("=" * 60)

    if not start_flask_thread():
        error_msg = "❌ Error iniciando Flask. Revisa los logs para más detalles."
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False

    # Paso 6: Iniciar túnel Cloudflare
    print("\n" + "=" * 60)
    print("PASO 6: Iniciando túnel Cloudflare")
    print("=" * 60)

    panel_url = start_cloudflare_tunnel()

    if not panel_url:
        error_msg = "❌ Error iniciando el túnel Cloudflare."
        console.print(Panel(error_msg, title="ERROR", border_style="red"))
        return False

    # Paso 7: Iniciar túnel SSH Oracle (única conexión para Minecraft)
    print("\n" + "=" * 60)
    print("PASO 7: Iniciando túnel SSH hacia Oracle")
    print("=" * 60)
    oracle_proc = start_oracle_tunnel()
    if oracle_proc:
        threading.Thread(target=keep_oracle_tunnel_alive, daemon=True).start()
        print(f"[OK] Jugadores pueden conectarse a: {ORACLE_HOST}:{ORACLE_REMOTE_PORT}")
    else:
        print("[WARN] Túnel Oracle no disponible. Verifica que oracle_key.pem esté en Drive.")

    # Paso 8: Mostrar resultado final
    print("\n" + "=" * 60)
    print("MINECOLAB PANEL LISTO")
    print("=" * 60)

    # Mostrar link clickable (funciona en Colab con click derecho)
    try:
        from IPython.display import display, HTML
        display(HTML(f'''
<div style="background:#1e293b;border:2px solid #22c55e;border-radius:12px;padding:24px;margin:16px 0;text-align:center;">
    <h2 style="color:#22c55e;margin:0 0 16px 0;">✅ MineColab Panel Listo</h2>
    <p style="color:#94a3b8;margin:0 0 8px 0;">Panel Web:</p>
    <a href="{panel_url}" target="_blank" style="color:#60a5fa;font-size:18px;font-weight:bold;text-decoration:underline;word-break:break-all;">{panel_url}</a>
    <p style="color:#64748b;margin-top:12px;font-size:13px;">Haz clic derecho → "Abrir en nueva pestaña" para abrir el panel</p>
</div>
'''))
    except ImportError:
        pass

    webbrowser.open(panel_url)

    print("\n" + "=" * 60)
    print("✅ SISTEMA ACTIVO")
    print("=" * 60)
    print("   No cierres esta celda.")
    print("   Gestiona tu servidor desde el panel web.")
    print("   Para detener todo, interrumpe esta celda (■)")
    print("=" * 60 + "\n")

    # MANTENER LA CELDA VIVA - Bucle infinito hasta interrupción
    try:
        while True:
            time.sleep(30)

            # Verificar que Flask sigue respondiendo
            try:
                import requests
                r = requests.get('http://localhost:5000/api/ping', timeout=5)
                if r.status_code != 200:
                    print("⚠️  Flask no responde correctamente, verificando...")
            except requests.RequestException:
                print("⚠️  Flask no responde en este ciclo...")
            except Exception:
                pass

            # Verificar estado del túnel Oracle
            if oracle_tunnel_process is not None:
                if oracle_tunnel_process.poll() is None:
                    print("[OK] Túnel Oracle activo")
                else:
                    print("[WARN] Túnel Oracle caído, reconectando...")

    except KeyboardInterrupt:
        print("\n🛑  Deteniendo MineColab...")
        cleanup()


def cleanup():
    """
    Detiene todos los procesos al interrumpir la celda.
    Limpieza ordenada de Minecraft, cloudflared y otros recursos.
    """
    import requests

    print("\n" + "-" * 60)
    print("CLEANUP - Deteniendo servicios...")
    print("-" * 60)

    # 1. Intentar detener Minecraft limpiamente via API
    try:
        r = requests.post('http://localhost:5000/api/server/stop', timeout=10)
        if r.status_code == 200:
            print("✅ Servidor Minecraft detenido via API")
        else:
            print("⚠️  Minecraft no estaba corriendo o error al detener")
    except requests.RequestException:
        print("⚠️  No se pudo conectar a Flask para detener Minecraft")
    except Exception:
        pass

    # 2. Matar proceso de cloudflared si existe
    global cloudflared_process
    if cloudflared_process is not None:
        try:
            cloudflared_process.terminate()
            print("✅ Túnel Cloudflare cerrado")
        except Exception as e:
            print(f"⚠️  Error cerrando cloudflared: {e}")

    # 3. Cerrar túnel Oracle si existe
    global oracle_tunnel_process
    if oracle_tunnel_process is not None:
        try:
            oracle_tunnel_process.terminate()
            print("✅ Túnel Oracle cerrado")
        except Exception as e:
            print(f"⚠️  Error cerrando túnel Oracle: {e}")

    # 4. Esperar un momento para que los procesos terminen
    time.sleep(2)

    print("\n" + "=" * 60)
    print("👋  MineColab detenido correctamente")
    print("=" * 60)


# =============================================================================
# MAIN
# =============================================================================

if __name__ == '__main__':
    launch()
