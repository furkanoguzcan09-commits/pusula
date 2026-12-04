"""
Google (Gmail) ile giriş - OAuth 2.0.

Kurulum (bir kez):
  1. https://console.cloud.google.com -> yeni proje -> "APIs & Services" -> "OAuth consent screen"
     (External seç, kendini test kullanıcısı ekle)
  2. "Credentials" -> "Create credentials" -> "OAuth client ID" -> Web application
     Authorized redirect URI: http://localhost:8000/api/google/geri
  3. Oluşan Client ID ve Client Secret'ı ortam değişkeni olarak ver:
       Windows : set GOOGLE_CLIENT_ID=... & set GOOGLE_CLIENT_SECRET=...
       Mac/Linux: export GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=...
  Port veya adres değişirse GOOGLE_REDIRECT ile aynı adresi ver.
"""
import json
import os
import secrets
import time
import urllib.parse
import urllib.request

CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
REDIRECT = os.environ.get("GOOGLE_REDIRECT", "http://localhost:8000/api/google/geri")
_STATE = {}  # csrf koruması: state -> zaman


def etkin():
    return bool(CLIENT_ID and CLIENT_SECRET)


def giris_url():
    st = secrets.token_urlsafe(16)
    _STATE[st] = time.time()
    # eski state'leri temizle (10 dakikadan eski)
    for k, t in list(_STATE.items()):
        if time.time() - t > 600:
            _STATE.pop(k, None)
    q = urllib.parse.urlencode({
        "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": "openid email profile", "state": st, "prompt": "select_account"})
    return "https://accounts.google.com/o/oauth2/v2/auth?" + q


def state_dogrula(st):
    return _STATE.pop(st, None) is not None


def kodu_takas(kod):
    """Yetkilendirme kodunu erişim belirteciyle değiştirir, kullanıcı bilgisini (e-posta, ad) alır."""
    veri = urllib.parse.urlencode({"code": kod, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
                                   "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode()
    with urllib.request.urlopen(urllib.request.Request(
            "https://oauth2.googleapis.com/token", data=veri, method="POST"), timeout=20) as r:
        belirteč = json.loads(r.read())["access_token"]
    with urllib.request.urlopen(urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": "Bearer " + belirteč}), timeout=20) as r:
        return json.loads(r.read())
