"""
Convertit les illustrations des cartes Art (frontend/photos/<nom>-art.png / .jpg / .jpeg) en versions légères .webp
(frontend/photos/<nom>-art.webp), pour que le site les charge vite sur téléphone. Les fichiers d'origine ne sont JAMAIS effacés ni modifiés.

Utilisation (depuis le dossier du projet) :
    .venv/Scripts/python.exe outils/convertir_art_webp.py              # convertit ce qui manque ou a changé
    .venv/Scripts/python.exe outils/convertir_art_webp.py --force      # refait tout
    .venv/Scripts/python.exe outils/convertir_art_webp.py --largeur 600 --qualite 75

Une personne qui a plusieurs fichiers (ex. marco-art.png et marco-art.jpeg) : le plus récent est utilisé.
Besoin de Pillow (déjà dans l'environnement .venv) : `uv pip install --python .venv/Scripts/python.exe pillow`.
"""
import argparse
import os
import sys

from PIL import Image, ImageOps

DOSSIER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend", "photos")
SOURCES = (".png", ".jpg", ".jpeg")


def ko(n):
    return "%d Ko" % round(n / 1024) if n < 1024 * 1024 else "%.1f Mo" % (n / 1024 / 1024)


def main():
    ap = argparse.ArgumentParser(description="Cartes Art : versions légères en .webp")
    ap.add_argument("--largeur", type=int, default=720, help="largeur maximale en pixels (720 par défaut)")
    ap.add_argument("--qualite", type=int, default=80, help="qualité webp de 1 à 100 (80 par défaut)")
    ap.add_argument("--force", action="store_true", help="refaire même les .webp déjà à jour")
    a = ap.parse_args()
    dossier = os.path.normpath(DOSSIER)
    # une source par personne : le fichier le plus récent
    par_nom = {}
    for f in os.listdir(dossier):
        base, ext = os.path.splitext(f)
        if base.lower().endswith("-art") and ext.lower() in SOURCES:
            chemin = os.path.join(dossier, f)
            if base not in par_nom or os.path.getmtime(chemin) > os.path.getmtime(par_nom[base]):
                par_nom[base] = chemin
    if not par_nom:
        print("Aucune image « nom-art » trouvée dans", dossier); return 1
    avant = apres = faits = 0
    for base in sorted(par_nom):
        src, dst = par_nom[base], os.path.join(dossier, base + ".webp")
        avant += os.path.getsize(src)
        if not a.force and os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
            apres += os.path.getsize(dst); print("  à jour   %-22s %s" % (base, ko(os.path.getsize(dst)))); continue
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
            if im.width > a.largeur:
                im = im.resize((a.largeur, round(im.height * a.largeur / im.width)), Image.LANCZOS)
            im.save(dst, "WEBP", quality=a.qualite, method=6)
        apres += os.path.getsize(dst); faits += 1
        print("  converti %-22s %8s -> %-8s (%dx%d)" % (base, ko(os.path.getsize(src)), ko(os.path.getsize(dst)), *Image.open(dst).size))
    print("\n%d image(s) convertie(s), %d au total. Poids : %s -> %s. Les fichiers d'origine n'ont pas été touchés." % (faits, len(par_nom), ko(avant), ko(apres)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
