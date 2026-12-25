"""Hazırlanan görselleri Instagram'da kaydırmalı gönderi olarak paylaşır.

Kullanım: paylas.py cikti_klasoru gorsel_adresi durum.json
INSTAGRAM_TOKEN ortam değişkeninden okunur ve hiçbir yere yazdırılmaz.
"""
import datetime as dt, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

API = os.environ.get("INSTAGRAM_API", "https://graph.facebook.com/v25.0")


def istek(yol, veri=None, **sorgu):
    adres = f"{API}/{yol}" + ("?" + urllib.parse.urlencode(sorgu) if sorgu else "")
    r = urllib.request.Request(adres, data=urllib.parse.urlencode(veri).encode() if veri else None,
                               headers={"Authorization": "Bearer " + os.environ["INSTAGRAM_TOKEN"]})
    try:
        with urllib.request.urlopen(r, timeout=60) as c:
            return json.load(c)
    except urllib.error.HTTPError as h:
        sys.exit(f"Instagram {yol} isteğini reddetti ({h.code}): {h.read().decode(errors='replace')[:600]}")


def hesap():
    if os.environ.get("INSTAGRAM_ID"):
        return os.environ["INSTAGRAM_ID"]
    d = istek("me/assigned_instagram_accounts", fields="id,username").get("data", [])
    if len(d) != 1:
        sys.exit(f"Anahtar {len(d)} Instagram hesabı görüyor, tam bir hesap bekleniyordu. INSTAGRAM_ID değişkenini ayarla.")
    print("Hesap:", d[0].get("username"))
    return d[0]["id"]


def bekle(kap):
    for _ in range(30):
        d = istek(kap, fields="status_code").get("status_code")
        if d in ("FINISHED", "PUBLISHED"):
            return
        if d in ("ERROR", "EXPIRED"):
            sys.exit(f"Instagram görseli işleyemedi: {d}")
        time.sleep(float(os.environ.get("BEKLEME", 10)))
    sys.exit("Instagram görselleri beş dakikada işlemedi")


def main():
    klasor, adres, yol = pathlib.Path(sys.argv[1]), sys.argv[2].rstrip("/"), pathlib.Path(sys.argv[3])
    sonuc = json.loads((klasor / "sonuc.json").read_text(encoding="utf-8"))
    bugun = str(dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date())
    if sonuc["sonuc"] != "hazir":
        sys.exit("Paylaşılacak gönderi yok: " + sonuc["neden"])
    if sonuc["gun"] != bugun:
        sys.exit(f"Gönderi {sonuc['gun']} gününe ait, paylaşılmadı")
    metin = (klasor / "metin.txt").read_text(encoding="utf-8")
    ig = hesap()
    # Durum kaydı önceki çalışmada yazılamadıysa aynı günü ikinci kez paylaşma.
    son = istek(f"{ig}/media", fields="caption,permalink", limit=10).get("data", [])
    ayni = next((m for m in son if (m.get("caption") or "").split(":")[0] == metin.split(":")[0]), None)
    if ayni:
        print("Bugünün gönderisi hesapta zaten var:", ayni.get("permalink"))
    else:
        cocuk = [istek(f"{ig}/media", {"image_url": f"{adres}/{p.name}", "is_carousel_item": "true"})["id"]
                 for p in sorted(klasor.glob("*.jpg"))]
        for c in cocuk:
            bekle(c)
        ana = istek(f"{ig}/media", {"media_type": "CAROUSEL", "children": ",".join(cocuk), "caption": metin})["id"]
        bekle(ana)
        no = istek(f"{ig}/media_publish", {"creation_id": ana})["id"]
        print("Paylaşıldı:", no)
    yol.write_text(json.dumps({"son_paylasim": bugun, "gorulen": sonuc["gorulen"]}, ensure_ascii=False, indent=0), encoding="utf-8")


if __name__ == "__main__":
    main()
