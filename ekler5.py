"""
Telegram için grafik: fiyat, SMA20, son 20 günün direnç ve destek çizgileri.
Grafik PNG olarak üretilir ve Telegram sendPhoto ile gönderilir.
Yatırım tavsiyesi değildir.
"""
import io
import os
import urllib.request
import uuid

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import yfinance as yf  # noqa: E402


def grafik_png(sembol, gun=90):
    df = yf.download(sembol, period="1y", interval="1d", progress=False, auto_adjust=True).dropna()
    if df is None or df.empty:
        return None
    k = df["Close"]
    if hasattr(k, "squeeze"):
        k = k.squeeze()
    k = k.tail(gun)
    s20 = k.rolling(20).mean()
    son20 = k.tail(20)
    direnc, destek = float(son20.max()), float(son20.min())

    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=110)
    ax.plot(k.index, k.values, color="#2563eb", lw=1.8, label="Fiyat")
    ax.plot(k.index, s20.values, color="#7c3aed", lw=1.2, label="SMA20")
    ax.axhline(direnc, color="#dc2626", ls="--", lw=1, label=f"Direnç {direnc:.2f}")
    ax.axhline(destek, color="#059669", ls="--", lw=1, label=f"Destek {destek:.2f}")
    ax.set_title(f"{sembol.replace('.IS', '')} son {gun} gün")
    ax.grid(alpha=0.25)
    ax.legend(fontsize=8)
    fig.autofmt_xdate()
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def telegram_foto(chat, png, aciklama=""):
    """Telegram'a fotoğraf gönderir (multipart/form-data)."""
    tok = os.environ.get("TG_TOKEN")
    if not tok or not png:
        return False
    sinir = uuid.uuid4().hex
    parcalar = []

    def alan(ad, deger):
        parcalar.append(f'--{sinir}\r\nContent-Disposition: form-data; name="{ad}"\r\n\r\n{deger}\r\n'.encode("utf-8"))

    alan("chat_id", chat)
    alan("caption", aciklama[:1000])
    parcalar.append((f'--{sinir}\r\nContent-Disposition: form-data; name="photo"; filename="grafik.png"\r\n'
                     f"Content-Type: image/png\r\n\r\n").encode("utf-8") + png + b"\r\n")
    parcalar.append(f"--{sinir}--\r\n".encode("utf-8"))
    istek = urllib.request.Request(
        f"https://api.telegram.org/bot{tok}/sendPhoto", data=b"".join(parcalar),
        headers={"Content-Type": f"multipart/form-data; boundary={sinir}"}, method="POST")
    with urllib.request.urlopen(istek, timeout=30) as r:
        return r.status == 200
