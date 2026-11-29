"""Junta screenshots lado a lado numa imagem só, reduzida (para revisão)."""
import sys

from PIL import Image

saida, largura, *entradas = sys.argv[1:]
largura = int(largura)
imgs = []
for e in entradas:
    im = Image.open(e).convert("RGB")
    im = im.crop((0, 0, im.width, min(im.height, int(im.width * 0.9))))
    im = im.resize((largura, int(im.height * largura / im.width)))
    imgs.append(im)
alto = max(i.height for i in imgs)
tela = Image.new("RGB", (largura * len(imgs) + 10 * (len(imgs) - 1), alto), "white")
x = 0
for im in imgs:
    tela.paste(im, (x, 0))
    x += largura + 10
tela.save(saida, "JPEG", quality=60, optimize=True)
print(saida, tela.size)
