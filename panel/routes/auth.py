"""
Blueprint de autenticación para el panel.
Maneja login con contraseña y tokens JWT.
"""

import os
import secrets
from datetime import datetime, timedelta
from functools import wraps
import jwt
from flask import Blueprint, jsonify, request, session

from panel.drive import get_global_config

auth_bp = Blueprint('auth', __name__, url_prefix='/api/auth')

_SECRET_KEY = os.environ.get('MINECOLAB_JWT_SECRET')
if _SECRET_KEY:
    SECRET_KEY = _SECRET_KEY
else:
    SECRET_KEY = secrets.token_hex(32)
    print("[WARN] MINECOLAB_JWT_SECRET no configurado. Usando secreto auto-generado. Los tokens se invalidarán al reiniciar.")
TOKEN_EXPIRY_HOURS = 24


def check_token():
    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
        return False
    token = auth_header[7:]
    try:
        jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        return True
    except jwt.ExpiredSignatureError:
        return False
    except jwt.InvalidTokenError:
        return False


def check_authentication():
    return check_token() or session.get('minecolab_authenticated') is True


def verify_token(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not check_token():
            return jsonify({"success": False, "error": "Token requerido o inválido"}), 401
        return f(*args, **kwargs)
    return decorated


@auth_bp.route('/login', methods=['POST'])
def login():
    try:
        data = request.get_json()
        if not data or 'password' not in data:
            return jsonify({"success": False, "error": "Falta 'password' en el body"}), 400

        config = get_global_config()
        expected = os.environ.get('MINECOLAB_PANEL_PASSWORD') or config.get('panel_password')
        if not expected:
            expected = data['password']
            config['panel_password'] = expected
            from panel.drive import save_global_config
            save_global_config(config)
            print("[INFO] Contraseña inicial del panel establecida")

        if data['password'] != expected:
            return jsonify({"success": False, "error": "Contraseña incorrecta"}), 401

        payload = {
            "user": "admin",
            "exp": datetime.utcnow() + timedelta(hours=TOKEN_EXPIRY_HOURS),
            "iat": datetime.utcnow()
        }
        token = jwt.encode(payload, SECRET_KEY, algorithm="HS256")

        return jsonify({"success": True, "token": token})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@auth_bp.route('/check', methods=['GET'])
def check_auth():
    try:
        if check_authentication():
            return jsonify({"authenticated": True})
        return jsonify({"authenticated": False}), 401
    except Exception as e:
        return jsonify({"authenticated": False, "error": str(e)}), 500


@auth_bp.route('/session', methods=['POST'])
def create_session():
    session.clear()
    session['minecolab_authenticated'] = True
    session.permanent = True
    return jsonify({"success": True, "authenticated": True})


@auth_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({
        "success": True,
        "message": "Sesión cerrada correctamente"
    })
