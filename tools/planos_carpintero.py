#!/usr/bin/env python3
"""Planos para el carpintero a partir de un modelo de Fusion 360.

Entrada: el `cuerpos.json` que escribe el script de Fusion `ListaCortes`
(tools/fusion/ListaCortes/). Toma como pieza de madera todo cuerpo con forma
de placa (espesor chico frente a las otras dos medidas); su medida de corte es
la caja mínima alineada con sus caras, y los agujeros, calados y rebajes se
leen de las aristas.

Salida: un PDF A3 apaisado con
  1. la lista de cortes (piezas iguales agrupadas, con cantidad y m² por material),
  2. una ficha por tipo de pieza (rectángulo acotado + canto con el espesor),
  3. el ensamble: isométrica con las letras, tres vistas acotadas y una tabla
     con la posición de cada pieza respecto de una esquina de referencia.

Uso:
    python3 tools/planos_carpintero.py hardware/mueble/datos/cuerpos.json \
        -o hardware/mueble/planos_carpintero.pdf --material Fenólico --dxf hardware/mueble/dxf
"""
import argparse
import json
import math
import os
import string
from collections import OrderedDict

from reportlab.lib.colors import Color, black, white
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfgen import canvas

PAG_W, PAG_H = landscape(A3)
MM = 72.0 / 25.4
MARGEN = 12 * MM
GRIS = Color(0.55, 0.55, 0.55)
GRIS_CLARO = Color(0.85, 0.85, 0.85)
RELLENO = Color(0.96, 0.90, 0.78)  # color madera

# ----------------------------------------------------------------- geometría


def sub(a, b):
    return [a[i] - b[i] for i in range(3)]


def dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def esquinas(t):
    """Las 8 esquinas de una tabla (centro, ejes, medidas) en mm."""
    c, e, m = t['centro'], t['ejes'], t['medidas']
    out = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            for sz in (-1, 1):
                s = (sx, sy, sz)
                out.append([c[k] + sum(s[i] * m[i] / 2 * e[i][k] for i in range(3))
                            for k in range(3)])
    return out


# índices de esquinas (sx,sy,sz binario) que forman cada cara
CARAS = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]


def cruz(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def base_vista(nombre, arriba, frente_hacia=None):
    """Devuelve (derecha, arriba, hacia_el_observador) en coordenadas del modelo.

    `frente_hacia` es el vector que apunta desde el mueble hacia quien lo mira
    de frente (por defecto −Y con Z arriba, +Z con Y arriba, como en Fusion).
    """
    u = [0, 0, 1] if arriba == 'z' else [0, 1, 0]
    f = frente_hacia or ([0, -1, 0] if arriba == 'z' else [0, 0, 1])
    r = cruz(u, f)
    frente = (r, u, f)
    superior = (r, [-x for x in f], u)
    derecha = (cruz(u, r), u, r)
    if nombre == 'frente':
        return frente
    if nombre == 'superior':
        return superior
    if nombre == 'derecha':
        return derecha
    # isométrica: girar 45° alrededor de "arriba" y bajar 35,26°
    r, u, f = frente
    a = math.radians(45)
    b = math.radians(35.264)
    # dirección hacia el observador: frente + derecha + arriba
    d = [f[k] * math.cos(a) * math.cos(b) + r[k] * math.sin(a) * math.cos(b) + u[k] * math.sin(b)
         for k in range(3)]
    der = [r[k] * math.cos(a) - f[k] * math.sin(a) for k in range(3)]
    arr = [d[1] * der[2] - d[2] * der[1], d[2] * der[0] - d[0] * der[2], d[0] * der[1] - d[1] * der[0]]
    return (der, arr, d)


# ------------------------------------------------------------------ lectura


def marco_local(c):
    """Ejes de la pieza: espesor = normal de la cara plana más grande; largo y
    ancho = las otras normales planas perpendiculares. Si no hay con qué, ejes
    del mundo. Completa centro/ejes/medidas como si fuera una tabla."""
    if c.get('tabla'):
        return c
    pts = [p for a in c.get('aristas', []) for p in a['pts']] or [c['bbox'][0], c['bbox'][1]]
    pl = sorted(c.get('planos', []), key=lambda f: -f['area_mm2'])
    ejes = None
    if pl:
        e3 = pl[0]['normal']
        cand = [f['normal'] for f in pl if abs(dot(f['normal'], e3)) < 1e-3]
        if cand:
            e1 = cand[0]
            e2 = [e3[1] * e1[2] - e3[2] * e1[1], e3[2] * e1[0] - e3[0] * e1[2], e3[0] * e1[1] - e3[1] * e1[0]]
            ejes = [e1, e2, e3]
    if ejes is None:
        ejes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    med, cen = [], []
    for e in ejes:
        pr = [dot(p, e) for p in pts]
        med.append(max(pr) - min(pr))
        cen.append((max(pr) + min(pr)) / 2)
    # ordenar: largo, ancho, espesor
    orden = sorted(range(3), key=lambda i: -med[i])
    ejes = [ejes[i] for i in orden]
    med = [med[i] for i in orden]
    cen = [cen[i] for i in orden]
    c['ejes'], c['medidas'] = ejes, med
    c['centro'] = [sum(cen[i] * ejes[i][k] for i in range(3)) for k in range(3)]
    orientar(c)
    return c


ARRIBA = [0, 0, 1]


def orientar(c):
    """Deja el marco de la pieza derecho y legible: el ancho apunta hacia
    arriba del mueble cuando se puede, y la vista principal se mira desde la
    cara de los rebajes (la de referencia para las profundidades)."""
    e1, e2, e3 = c['ejes']
    if dot(e2, ARRIBA) < -1e-6 or (abs(dot(e2, ARRIBA)) < 1e-6 and dot(e1, ARRIBA) < -1e-6):
        e2 = [-x for x in e2]
    e3 = cruz(e1, e2)
    c['ejes'] = [e1, e2, e3]
    if c.get('planos') and cara_de_referencia(c) == 0:
        c['ejes'] = [[-x for x in e1], e2, [-x for x in e3]]


def cargar(path, solo_puras=False):
    with open(path) as fh:
        datos = json.load(fh)
    if solo_puras:
        tablas = [c for c in datos['cuerpos'] if c.get('tabla')]
        otros = [c for c in datos['cuerpos'] if not c.get('tabla')]
    else:
        # todo cuerpo con forma de placa (espesor chico frente a las otras medidas)
        tablas, otros = [], []
        for c in datos['cuerpos']:
            marco_local(c)
            m = c['medidas']
            (tablas if m[2] <= 0.35 * m[1] else otros).append(c)
    return datos, tablas, otros


def agrupar(tablas, paso=0.5):
    """Agrupa piezas iguales: medidas redondeadas a `paso` mm + material."""
    grupos = OrderedDict()
    def clave(t):
        m = sorted((round(x / paso) * paso for x in t['medidas']), reverse=True)
        return (tuple(m), t.get('material', ''), len(t.get('aristas', [])))
    for t in sorted(tablas, key=lambda t: (-max(t['medidas']), -sorted(t['medidas'])[1])):
        k = clave(t)
        grupos.setdefault(k, []).append(t)
    letras = list(string.ascii_uppercase) + ['A' + x for x in string.ascii_uppercase]
    out = []
    for i, (k, ts) in enumerate(grupos.items()):
        (L, A, E), mat, _ = k
        for t in ts:
            t['letra'] = letras[i]
        L, A, E = ts[0]['medidas'] if not ts[0].get('tabla') else sorted(ts[0]['medidas'], reverse=True)
        out.append({'letra': letras[i], 'largo': L, 'ancho': A, 'espesor': E,
                    'material': mat, 'cantidad': len(ts), 'piezas': ts})
    return out


def fmt(x):
    """mm con coma decimal y sin decimales inútiles."""
    s = ('%.1f' % x).rstrip('0').rstrip('.')
    return s.replace('.', ',')


# ------------------------------------------------------------------- dibujo


class Hoja:
    def __init__(self, c, titulo, doc, n):
        self.c = c
        c.setLineWidth(0.8)
        c.rect(MARGEN, MARGEN, PAG_W - 2 * MARGEN, PAG_H - 2 * MARGEN)
        # rótulo
        rw, rh = 150 * MM, 18 * MM
        x0, y0 = PAG_W - MARGEN - rw, MARGEN
        c.rect(x0, y0, rw, rh)
        c.setFont('Helvetica-Bold', 12)
        c.drawString(x0 + 3 * MM, y0 + rh - 7 * MM, titulo)
        c.setFont('Helvetica', 8)
        c.drawString(x0 + 3 * MM, y0 + 4 * MM, '%s  ·  medidas en mm  ·  hoja %d' % (doc, n))


def cota(c, p1, p2, off, texto, tam=7):
    """Cota lineal entre p1 y p2 (puntos en la hoja), desplazada `off` hacia
    la izquierda del sentido p1→p2."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return
    nx, ny = -dy / L, dx / L
    a = (p1[0] + nx * off, p1[1] + ny * off)
    b = (p2[0] + nx * off, p2[1] + ny * off)
    c.setStrokeColor(GRIS)
    c.setLineWidth(0.3)
    s = 1 if off >= 0 else -1
    c.line(p1[0] + nx * 1.5 * s, p1[1] + ny * 1.5 * s, a[0] + nx * 2 * s, a[1] + ny * 2 * s)
    c.line(p2[0] + nx * 1.5 * s, p2[1] + ny * 1.5 * s, b[0] + nx * 2 * s, b[1] + ny * 2 * s)
    c.setStrokeColor(black)
    c.line(a[0], a[1], b[0], b[1])
    for (q, d) in ((a, 1), (b, -1)):  # trazos oblicuos de arquitecto
        ux, uy = dx / L * d, dy / L * d
        c.line(q[0] - (ux + nx) * 1.6, q[1] - (uy + ny) * 1.6,
               q[0] + (ux + nx) * 1.6, q[1] + (uy + ny) * 1.6)
    c.saveState()
    c.translate((a[0] + b[0]) / 2 + nx * 1.5 * s, (a[1] + b[1]) / 2 + ny * 1.5 * s)
    ang = math.degrees(math.atan2(dy, dx))
    if ang > 90.01 or ang < -89.99:
        ang += 180
    c.rotate(ang)
    c.setFont('Helvetica', tam)
    c.setFillColor(black)
    y = 1.2 if s > 0 or ang != math.degrees(math.atan2(dy, dx)) else -tam
    c.drawCentredString(0, 1.2 if off >= 0 else -tam, texto)
    c.restoreState()


def proyectar(tablas, otros, base, origen):
    der, arr, obs = base
    caras = []
    for t in tablas:
        P = esquinas(t)
        for cara in CARAS:
            pts3 = [P[i] for i in cara]
            pts = [(dot(sub(p, origen), der), dot(sub(p, origen), arr)) for p in pts3]
            prof = sum(dot(p, obs) for p in pts3) / 4
            caras.append((prof, pts, t, False, pts3))
    for o in otros:
        mn, mx = o['bbox']
        t = {'centro': [(mn[k] + mx[k]) / 2 for k in range(3)],
             'ejes': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
             'medidas': [mx[k] - mn[k] for k in range(3)]}
        P = esquinas(t)
        for cara in CARAS:
            pts3 = [P[i] for i in cara]
            pts = [(dot(sub(p, origen), der), dot(sub(p, origen), arr)) for p in pts3]
            prof = sum(dot(p, obs) for p in pts3) / 4
            caras.append((prof, pts, o, True, pts3))
    caras.sort(key=lambda x: x[0])
    return caras


def dibujar_vista(c, tablas, otros, base, caja, origen, titulo, letras=True,
                  acotar=None):
    """Dibuja una vista dentro de caja=(x,y,w,h). Devuelve escala y función a hoja."""
    caras = proyectar(tablas, otros if otros is not None else [], base, origen)
    xs = [p[0] for f in caras for p in f[1]]
    ys = [p[1] for f in caras for p in f[1]]
    x0, y0, w, h = caja
    pad = 22 * MM if acotar else 6 * MM
    esc = min((w - 2 * pad) / max(1e-6, max(xs) - min(xs)),
              (h - 2 * pad - 8 * MM) / max(1e-6, max(ys) - min(ys)))
    ox = x0 + pad + ((w - 2 * pad) - (max(xs) - min(xs)) * esc) / 2 - min(xs) * esc
    oy = y0 + pad + ((h - 2 * pad - 8 * MM) - (max(ys) - min(ys)) * esc) / 2 - min(ys) * esc
    H = lambda p: (ox + p[0] * esc, oy + p[1] * esc)
    c.setLineWidth(0.5)
    der_, arr_, _ = base
    for prof, pts, t, es_otro, p3 in caras:
        q = [H(p) for p in pts]
        path = c.beginPath()
        path.moveTo(*q[0])
        for p in q[1:]:
            path.lineTo(*p)
        path.close()
        c.setFillColor(GRIS_CLARO if es_otro else RELLENO)
        c.setStrokeColor(GRIS if es_otro else black)
        c.setLineWidth(0.25 if es_otro else 0.5)
        c.drawPath(path, fill=1, stroke=1)
        if not es_otro and t.get('aristas'):
            # aristas de la pieza que caen sobre esta cara (calados, agujeros)
            nrm = cruz(sub(p3[1], p3[0]), sub(p3[3], p3[0]))
            nn = math.sqrt(dot(nrm, nrm)) or 1
            nrm = [x / nn for x in nrm]
            d0 = dot(nrm, p3[0])
            c.setLineWidth(0.2)
            c.setStrokeColor(black)
            for a in t['aristas']:
                if len(a['pts']) < 2 or any(abs(dot(nrm, q3) - d0) > 0.3 for q3 in a['pts']):
                    continue
                pp = [H((dot(sub(q3, origen), der_), dot(sub(q3, origen), arr_))) for q3 in a['pts']]
                path = c.beginPath()
                path.moveTo(*pp[0])
                for q2 in pp[1:]:
                    path.lineTo(*q2)
                c.drawPath(path, fill=0, stroke=1)
            c.setLineWidth(0.5)
    if letras:
        der, arr, obs = base
        c.setFont('Helvetica-Bold', 7)
        c.setFillColor(Color(0.6, 0.1, 0.1))
        # letra sobre la cara más cercana de cada tabla
        vistas = {}
        for prof, pts, t, es_otro, _ in caras:
            if not es_otro:
                vistas[id(t)] = (pts, t)
        def dentro(pt, poly):
            x, y = pt
            ins = False
            for i in range(len(poly)):
                (x1, y1), (x2, y2) = poly[i], poly[i - 1]
                if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1:
                    ins = not ins
            return ins
        cercanas = {}
        for prof, pts, t, es_otro, _ in caras:
            if not es_otro:
                cercanas[id(t)] = prof
        for pts, t in vistas.values():
            cx = sum(p[0] for p in pts) / 4
            cy = sum(p[1] for p in pts) / 4
            pmax = cercanas[id(t)]
            if any(pr > pmax + 1e-6 and not eo and tt is not t and dentro((cx, cy), pp)
                   for pr, pp, tt, eo, _ in caras):
                continue
            hx, hy = H((cx, cy))
            c.drawCentredString(hx, hy - 2.5, t['letra'])
        c.setFillColor(black)
    c.setFont('Helvetica-Bold', 10)
    c.drawString(x0 + 3 * MM, y0 + h - 6 * MM, titulo)
    c.setFont('Helvetica', 7)
    c.drawString(x0 + 3 * MM, y0 + h - 10 * MM, 'escala aprox. 1:%d' % round(1 / (esc / MM)))
    if acotar:
        acotar_vista(c, tablas, base, origen, H)
    return esc, H


def acotar_vista(c, tablas, base, origen, H):
    """Cotas encadenadas abajo y a la izquierda + cota total."""
    der, arr, _ = base
    def bordes(eje):
        vals = []
        for t in tablas:
            pr = [dot(sub(p, origen), eje) for p in esquinas(t)]
            vals += [min(pr), max(pr)]
        vals = sorted(vals)
        uniq = []
        for v in vals:
            if not uniq or v - uniq[-1] > 0.25:
                uniq.append(v)
        return uniq
    bx, by = bordes(der), bordes(arr)
    ymin, xmin = by[0], bx[0]
    # horizontal
    if len(bx) <= 24:
        for a, b in zip(bx, bx[1:]):
            cota(c, H((b, ymin)), H((a, ymin)), 8 * MM, fmt(b - a), 6)
    cota(c, H((bx[-1], ymin)), H((bx[0], ymin)), 15 * MM, fmt(bx[-1] - bx[0]), 8)
    # vertical
    if len(by) <= 24:
        for a, b in zip(by, by[1:]):
            cota(c, H((xmin, a)), H((xmin, b)), 8 * MM, fmt(b - a), 6)
    cota(c, H((xmin, by[0])), H((xmin, by[-1])), 15 * MM, fmt(by[-1] - by[0]), 8)


def tabla_texto(c, x, y, cols, filas, anchos, alto=5.2 * MM, tam=8):
    c.setFont('Helvetica-Bold', tam)
    cx = x
    c.setFillColor(Color(0.92, 0.92, 0.92))
    c.rect(x, y - alto, sum(anchos), alto, fill=1, stroke=0)
    c.setFillColor(black)
    for col, w in zip(cols, anchos):
        c.drawString(cx + 1.5 * MM, y - alto + 1.6 * MM, col)
        cx += w
    y -= alto
    c.setFont('Helvetica', tam)
    c.setLineWidth(0.3)
    for fila in filas:
        cx = x
        for v, w in zip(fila, anchos):
            c.drawString(cx + 1.5 * MM, y - alto + 1.6 * MM, str(v))
            cx += w
        c.line(x, y - alto, x + sum(anchos), y - alto)
        y -= alto
    return y


# ------------------------------------------------------------------- hojas


def hoja_lista(c, doc, grupos, n, imagen=None):
    Hoja(c, 'Lista de cortes', doc, n)
    x, y = MARGEN + 8 * MM, PAG_H - MARGEN - 10 * MM
    c.setFont('Helvetica-Bold', 16)
    c.drawString(x, y, 'Lista de cortes — %s' % doc)
    c.setFont('Helvetica', 9)
    c.drawString(x, y - 6 * MM, 'Medidas finales de cada pieza (largo × ancho × espesor), sin sobremedida de corte. '
                 'Cada letra tiene su hoja con los agujeros, calados y rebajes acotados.')
    filas = []
    tot_mat = OrderedDict()
    for g in grupos:
        area = g['largo'] * g['ancho'] / 1e6 * g['cantidad']
        k = (g['material'] or 'sin material asignado', round(g['espesor'], 1))
        tot_mat[k] = tot_mat.get(k, 0) + area
        nombres = sorted({t['nombre'] for t in g['piezas']})
        nom = ', '.join(nombres)
        if len(nom) > 48:
            nom = nom[:45] + '…'
        filas.append([g['letra'], fmt(g['largo']), fmt(g['ancho']), fmt(g['espesor']),
                      g['cantidad'], g['material'] or '—', ('%.3f' % area).replace('.', ','), nom])
    anchos = [14 * MM, 24 * MM, 24 * MM, 20 * MM, 18 * MM, 60 * MM, 22 * MM, 110 * MM]
    yy = tabla_texto(c, x, y - 14 * MM, ['Pieza', 'Largo', 'Ancho', 'Espesor', 'Cant.',
                                         'Material', 'm²', 'Nombre en el modelo'], filas, anchos)
    total = sum(g['cantidad'] for g in grupos)
    c.setFont('Helvetica-Bold', 9)
    c.drawString(x, yy - 6 * MM, 'Total: %d piezas, %d tipos distintos.' % (total, len(grupos)))
    yy -= 14 * MM
    filas2 = [[m, fmt(e), ('%.3f' % a).replace('.', ',')] for (m, e), a in tot_mat.items()]
    tabla_texto(c, x, yy, ['Material', 'Espesor', 'm² netos'], filas2, [70 * MM, 22 * MM, 25 * MM])
    if imagen and os.path.exists(imagen):
        iw, ih = 150 * MM, 100 * MM
        c.drawImage(imagen, PAG_W - MARGEN - iw - 4 * MM, MARGEN + 24 * MM, iw, ih,
                    preserveAspectRatio=True, anchor='c')
        c.setFont('Helvetica', 7)
        c.drawString(PAG_W - MARGEN - iw - 4 * MM, MARGEN + 22 * MM, 'Captura del modelo en Fusion 360')


def hoja_fichas(c, doc, grupos, n0):
    """Seis fichas por hoja: cada tipo de pieza acotada."""
    n = n0
    por_hoja = 6
    for i in range(0, len(grupos), por_hoja):
        Hoja(c, 'Piezas', doc, n)
        n += 1
        area_w = PAG_W - 2 * MARGEN
        area_h = PAG_H - 2 * MARGEN - 20 * MM
        cw, ch = area_w / 3, area_h / 2
        lote = grupos[i:i + por_hoja]
        esc = min(min((cw - 40 * MM) / g['largo'], (ch - 50 * MM) / g['ancho']) for g in lote)
        for j, g in enumerate(lote):
            cx = MARGEN + (j % 3) * cw
            cy = PAG_H - MARGEN - (j // 3 + 1) * ch
            c.setLineWidth(0.3)
            c.setStrokeColor(GRIS_CLARO)
            c.rect(cx, cy, cw, ch)
            c.setStrokeColor(black)
            c.setFont('Helvetica-Bold', 22)
            c.drawString(cx + 4 * MM, cy + ch - 12 * MM, g['letra'])
            c.setFont('Helvetica', 9)
            c.drawString(cx + 16 * MM, cy + ch - 8 * MM, '%s × %s × %s mm' % (
                fmt(g['largo']), fmt(g['ancho']), fmt(g['espesor'])))
            c.drawString(cx + 16 * MM, cy + ch - 13 * MM, 'Cantidad: %d   ·   %s' % (
                g['cantidad'], g['material'] or 'material sin asignar'))
            w, h = g['largo'] * esc, g['ancho'] * esc
            x0 = cx + (cw - w) / 2
            y0 = cy + 22 * MM + (ch - 50 * MM - h) / 2
            c.setFillColor(RELLENO)
            c.setLineWidth(0.7)
            c.rect(x0, y0, w, h, fill=1, stroke=1)
            c.setFillColor(black)
            cota(c, (x0 + w, y0), (x0, y0), 7 * MM, fmt(g['largo']), 8)
            cota(c, (x0, y0), (x0, y0 + h), 7 * MM, fmt(g['ancho']), 8)
            # canto: el espesor, exagerado si hace falta para que se lea
            e = max(g['espesor'] * esc, 1.5 * MM)
            ye = y0 + h + 6 * MM
            c.setFillColor(RELLENO)
            c.rect(x0, ye, w, e, fill=1, stroke=1)
            c.setFillColor(black)
            c.setFont('Helvetica', 7)
            c.drawString(x0 + w + 2 * MM, ye + e / 2 - 2, 'espesor %s' % fmt(g['espesor']))
        c.setFont('Helvetica', 7)
        c.drawString(MARGEN + 4 * MM, MARGEN + 4 * MM,
                     'Todas las piezas de esta hoja a la misma escala, aprox. 1:%d.' % round(1 / (esc / MM)))
        c.showPage()
    return n


def hoja_ensamble(c, doc, tablas, otros, arriba, n, con_otros, fh=None):
    Hoja(c, 'Ensamble', doc, n)
    allp = [p for t in tablas for p in esquinas(t)]
    origen = [min(p[k] for p in allp) for k in range(3)]
    W = PAG_W - 2 * MARGEN
    Hh = PAG_H - 2 * MARGEN
    # isométrica grande arriba a la izquierda, vistas acotadas alrededor
    dibujar_vista(c, tablas, otros if con_otros else [], base_vista('iso', arriba, fh),
                  (MARGEN, MARGEN + Hh / 2, W / 2, Hh / 2), origen, 'Isométrica')
    dibujar_vista(c, tablas, [], base_vista('frente', arriba, fh),
                  (MARGEN + W / 2, MARGEN + Hh / 2, W / 2, Hh / 2), origen, 'Vista frontal',
                  acotar=True)
    dibujar_vista(c, tablas, [], base_vista('superior', arriba, fh),
                  (MARGEN, MARGEN + 20 * MM, W / 2, Hh / 2 - 20 * MM), origen, 'Vista superior',
                  acotar=True)
    dibujar_vista(c, tablas, [], base_vista('derecha', arriba, fh),
                  (MARGEN + W / 2, MARGEN + 20 * MM, W / 2, Hh / 2 - 20 * MM), origen,
                  'Vista lateral derecha', acotar=True)
    c.showPage()


def hoja_posiciones(c, doc, tablas, arriba, n, fh=None):
    Hoja(c, 'Posición de cada pieza', doc, n)
    allp = [p for t in tablas for p in esquinas(t)]
    origen = [min(p[k] for p in allp) for k in range(3)]
    r_, u_, f_ = base_vista('frente', arriba, fh)
    ejes = (r_, [-x for x in f_], u_)  # a lo largo, profundidad desde el frente, altura
    nombres = ('A lo largo', 'Profundidad', 'Altura')
    origen = [min(dot(p, e) for p in allp) for e in ejes]
    origen = [sum(origen[i] * ejes[i][k] for i in range(3)) for k in range(3)]
    x, y = MARGEN + 8 * MM, PAG_H - MARGEN - 10 * MM
    c.setFont('Helvetica-Bold', 14)
    c.drawString(x, y, 'Posición de cada pieza')
    c.setFont('Helvetica', 9)
    c.drawString(x, y - 6 * MM, 'Mirando el mueble de frente (como en la vista frontal): desde la esquina de abajo, a la izquierda y '
                 'adelante, hasta la esquina más cercana de cada pieza. Medidas en mm.')
    filas = []
    for t in sorted(tablas, key=lambda t: (t['letra'], t['centro'][0])):
        P = esquinas(t)
        mn = [min(dot(sub(p, origen), e) for p in P) for e in ejes]
        ext = [max(dot(sub(p, origen), e) for p in P) - mn[i] for i, e in enumerate(ejes)]
        filas.append([t['letra'], t['nombre'][:40]] + [fmt(v) for v in mn] + [fmt(v) for v in ext])
    cols = ['Pieza', 'Nombre'] + list(nombres) + ['ocupa a lo largo', 'ocupa en prof.', 'ocupa en alt.']
    anchos = [14 * MM, 75 * MM] + [32 * MM] * 3 + [28 * MM] * 3
    por_hoja = int((y - 20 * MM - MARGEN - 24 * MM) / (5.2 * MM))
    for i in range(0, len(filas), por_hoja):
        if i:
            c.showPage()
            n += 1
            Hoja(c, 'Posición de cada pieza (cont.)', doc, n)
            y = PAG_H - MARGEN - 10 * MM
        tabla_texto(c, x, y - 14 * MM, cols, filas[i:i + por_hoja], anchos)
    c.showPage()
    return n + 1


# ------------------------------------------------------- mecanizados por pieza


def local(t, p):
    """Coordenadas (u, v, z) de un punto en el marco de la pieza, desde su
    esquina mínima: u a lo largo, v a lo ancho, z en el espesor."""
    c, e, m = t['centro'], t['ejes'], t['medidas']
    return [dot(sub(p, c), e[i]) + m[i] / 2 for i in range(3)]


def cara_de_referencia(t):
    """La cara desde la que se miden las profundidades: la de menor área (la
    que tiene los rebajes). Devuelve 0 si es la de z=0, o E si es la otra."""
    E = t['medidas'][2]
    caras = {}
    for f in t.get('planos', []):
        if abs(dot(f['normal'], t['ejes'][2])) > 0.99:
            z = local(t, f['punto'])[2]
            if z < 0.05:
                caras[0] = f['area_mm2']
            elif z > E - 0.05:
                caras[E] = f['area_mm2']
    if len(caras) == 2 and caras[E] < caras[0] - 1:
        return E
    return 0


def mecanizados(t, tol=0.3):
    """Agujeros, ranuras y rebajes vistos desde la cara principal.

    Todo en coordenadas (u, v) de la pieza; las profundidades `z0`–`z1` se
    miden desde la cara de referencia (la de los rebajes)."""
    E = t['medidas'][2]
    ref = cara_de_referencia(t)
    prof = lambda z: abs(z - ref)
    circ, arcos = [], []
    for a in t.get('aristas', []):
        if 'radio' not in a or len(a['pts']) < 2:
            continue
        pl = [local(t, q) for q in a['pts']]
        if max(q[2] for q in pl) - min(q[2] for q in pl) > tol:
            continue  # no es paralelo a la cara: es de un canto
        cl = local(t, a['centro'])
        completo = math.dist(a['pts'][0], a['pts'][-1]) < 1e-3
        if completo:
            circ.append((cl, a['radio']))
        else:
            cuerda = math.dist(a['pts'][0], a['pts'][-1])
            if abs(cuerda - 2 * a['radio']) < 0.02 * a['radio'] + 0.05:  # media vuelta
                arcos.append((cl, a['radio']))

    def dedupe(lista):
        grupos = []
        for cl, r in lista:
            for g in grupos:
                if abs(g['u'] - cl[0]) < tol and abs(g['v'] - cl[1]) < tol and abs(g['r'] - r) < tol:
                    g['z'].append(prof(cl[2]))
                    break
            else:
                grupos.append({'u': cl[0], 'v': cl[1], 'r': r, 'z': [prof(cl[2])]})
        for g in grupos:
            g['z0'], g['z1'] = min(g['z']), max(g['z'])
        return grupos

    agujeros = dedupe(circ)
    arcs = dedupe(arcos)
    ranuras, usados = [], set()
    for i, a in enumerate(arcs):
        if i in usados:
            continue
        mejor, dmin = None, 1e9
        for j, b in enumerate(arcs):
            if j == i or j in usados or abs(a['r'] - b['r']) > tol or abs(a['z0'] - b['z0']) > tol:
                continue
            d = math.hypot(a['u'] - b['u'], a['v'] - b['v'])
            if 1e-3 < d < dmin:
                mejor, dmin = j, d
        if mejor is not None and dmin < 20 * a['r']:
            b = arcs[mejor]
            usados |= {i, mejor}
            ranuras.append({'u': (a['u'] + b['u']) / 2, 'v': (a['v'] + b['v']) / 2,
                            'ancho': 2 * a['r'], 'largo': dmin + 2 * a['r'],
                            'vertical': abs(a['u'] - b['u']) < abs(a['v'] - b['v']),
                            'z0': a['z0'], 'z1': a['z1']})
    # rebajes: caras planas paralelas a la cara principal, a media profundidad
    rebajes = OrderedDict()
    for f in t.get('planos', []):
        if abs(dot(f['normal'], t['ejes'][2])) > 0.99:
            z = local(t, f['punto'])[2]
            if tol < z < E - tol and f['area_mm2'] > 20:
                k = round(prof(z), 1)
                rebajes[k] = rebajes.get(k, 0) + 1
    return agujeros, ranuras, rebajes, ref


def agujeros_eje(t, k, tol=0.3):
    """Agujeros cuyo eje es el eje local k de la pieza (0 = largo, 1 = ancho).
    Devuelve dicts con la posición en los otros dos ejes y el tramo que ocupan
    a lo largo de k."""
    otros = [i for i in range(3) if i != k]
    grupos = []
    for a in t.get('aristas', []):
        if 'radio' not in a or len(a['pts']) < 2 or math.dist(a['pts'][0], a['pts'][-1]) > 1e-3:
            continue
        pl = [local(t, q) for q in a['pts']]
        if max(q[k] for q in pl) - min(q[k] for q in pl) > tol:
            continue
        cl = local(t, a['centro'])
        for g in grupos:
            if all(abs(g['p'][i] - cl[i]) < tol for i in otros) and abs(g['r'] - a['radio']) < tol:
                g['k'].append(cl[k])
                break
        else:
            grupos.append({'p': cl, 'r': a['radio'], 'k': [cl[k]]})
    M = t['medidas'][k]
    out = []
    for g in grupos:
        k0, k1 = min(g['k']), max(g['k'])
        if k1 - k0 > M - tol:
            lado, prof = 'pasante', None
        elif k0 < tol:
            lado, prof = 'min', k1
        elif k1 > M - tol:
            lado, prof = 'max', M - k0
        else:
            lado, prof = 'interno', k1 - k0
        out.append({'a': g['p'][otros[0]], 'b': g['p'][otros[1]], 'r': g['r'],
                    'lado': lado, 'prof': prof, 'unico': len(g['k']) == 1})
    return out


def desc_prof(z0, z1, E, tol=0.3):
    if z1 - z0 > E - tol:
        return 'pasante'
    if z1 > E - tol and z0 > tol:
        return 'pasante desde el fondo del rebaje (%s)' % fmt(z0)
    if z0 < tol:
        return 'ciego, prof. %s' % fmt(z1)
    return 'de %s a %s de prof.' % (fmt(z0), fmt(z1))


def unicos(vals, tol=0.3):
    out = []
    for v in sorted(vals):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def dibujar_aristas(c, t, ejes_idx, H, ancho=0.4, ventana=None):
    """Proyecta las aristas de la pieza sobre dos de sus ejes. `ventana`
    (umin, umax, vmin, vmax) limita a las aristas que caen enteras adentro."""
    c.setLineWidth(ancho)
    c.setStrokeColor(black)
    for a in t.get('aristas', []):
        pl = [local(t, q) for q in a['pts']]
        if len(pl) < 2:
            continue
        if ventana and not all(ventana[0] <= q[0] <= ventana[1] and ventana[2] <= q[1] <= ventana[3]
                               for q in pl):
            continue
        path = c.beginPath()
        path.moveTo(*H((pl[0][ejes_idx[0]], pl[0][ejes_idx[1]])))
        for q in pl[1:]:
            path.lineTo(*H((q[ejes_idx[0]], q[ejes_idx[1]])))
        c.drawPath(path, fill=0, stroke=1)


def hoja_pieza(c, doc, g, n):
    t = g['piezas'][0]
    L, A, E = t['medidas']
    Hoja(c, 'Pieza %s' % g['letra'], doc, n)
    x0, y0 = MARGEN, MARGEN + 20 * MM
    W, Hh = PAG_W - 2 * MARGEN, PAG_H - 2 * MARGEN - 20 * MM
    c.setFont('Helvetica-Bold', 28)
    c.drawString(x0 + 6 * MM, PAG_H - MARGEN - 14 * MM, g['letra'])
    nombres = ', '.join(sorted({p['nombre'] for p in g['piezas']}))
    c.setFont('Helvetica-Bold', 12)
    c.drawString(x0 + 22 * MM, PAG_H - MARGEN - 8 * MM, nombres)
    c.setFont('Helvetica', 10)
    c.drawString(x0 + 22 * MM, PAG_H - MARGEN - 14 * MM, '%s × %s × %s mm   ·   cantidad: %d   ·   %s' % (
        fmt(L), fmt(A), fmt(E), g['cantidad'], g['material'] or 'material sin asignar'))
    agujeros, ranuras, rebajes, ref = mecanizados(t)
    grandes = [r for r in ranuras if r['ancho'] > 15]
    hay_detalle = bool(grandes)
    # vista principal arriba, a lo ancho de la hoja
    zona_w = W - 60 * MM
    zona_h = Hh - 110 * MM
    esc = min(zona_w / L, zona_h / A)
    ex = max(E * esc, 2 * MM) / E
    ox = x0 + 30 * MM + (zona_w - L * esc) / 2
    oy = PAG_H - MARGEN - 58 * MM - A * esc
    H = lambda p: (ox + p[0] * esc, oy + p[1] * esc)
    c.setFillColor(RELLENO)
    c.rect(ox, oy, L * esc, A * esc, fill=1, stroke=0)
    c.setFillColor(black)
    if t.get('aristas'):
        dibujar_aristas(c, t, (0, 1), H, 0.3)
    else:
        c.rect(ox, oy, L * esc, A * esc)
    cota(c, H((L, 0)), H((0, 0)), 20 * MM, fmt(L), 9)
    cota(c, H((0, 0)), H((0, A)), 20 * MM, fmt(A), 9)
    # cotas encadenadas: centros de las ranuras grandes si hay; si no, de los agujeros
    claves = grandes if grandes else agujeros
    us = unicos([0, L] + [h['u'] for h in claves])
    vs = unicos([0, A] + [h['v'] for h in claves])
    if len(us) > 2:
        for a, b in zip(us, us[1:]):
            cota(c, H((b, 0)), H((a, 0)), 11 * MM, fmt(b - a), 5 if len(us) > 20 else 6)
    if len(vs) > 2:
        for a, b in zip(vs, vs[1:]):
            cota(c, H((0, a)), H((0, b)), 11 * MM, fmt(b - a), 6)
    # si hay ranuras grandes, los agujeros chicos se acotan arriba
    if grandes and agujeros:
        ch = [h for h in agujeros if h['z1'] - h['z0'] > E - 0.3]  # los pasantes del borde
        us2 = unicos([0, L] + [h['u'] for h in ch])
        vs2 = unicos([0, A] + [h['v'] for h in ch])
        if 2 < len(us2) < 40:
            for a, b in zip(us2, us2[1:]):
                cota(c, H((a, A)), H((b, A)), 7 * MM, fmt(b - a), 5)
        if 2 < len(vs2) < 40:
            for a, b in zip(vs2, vs2[1:]):
                cota(c, H((L, b)), H((L, a)), 7 * MM, fmt(b - a), 5)
    # canto (mirando desde abajo): largo × espesor
    cy = oy - 32 * MM - E * ex
    H2 = lambda p: (ox + p[0] * esc, cy + p[1] * ex)
    c.setFillColor(RELLENO)
    c.rect(ox, cy, L * esc, E * ex, fill=1, stroke=0)
    c.setFillColor(black)
    if t.get('aristas'):
        dibujar_aristas(c, t, (0, 2), H2, 0.25)
    else:
        c.rect(ox, cy, L * esc, E * ex)
    c.setFont('Helvetica', 7)
    c.drawString(ox, cy - 4 * MM, 'Canto inferior%s' % ('' if abs(ex - esc) < 1e-9 else ' (espesor exagerado)'))
    cota(c, H2((L, E)), H2((L, 0)), -6 * MM, fmt(E), 7)
    canto_v = agujeros_eje(t, 1)
    if canto_v:
        us = unicos([0, L] + [h['a'] for h in canto_v])
        for a_, b_ in zip(us, us[1:]):
            cota(c, H2((a_, E)), H2((b_, E)), 4 * MM, fmt(b_ - a_), 5 if len(us) > 20 else 6)
        zs = unicos([h['b'] for h in canto_v])
        c.setFont('Helvetica', 6.5)
        if len(zs) == 1 and abs(zs[0] - E / 2) < 0.3:
            txt = 'centrados en el espesor (a %s mm de cada cara)' % fmt(E / 2)
        else:
            txt = 'a %s mm de la cara inferior en esta vista' % ' / '.join(fmt(z) for z in zs)
        c.drawString(ox, cy - 13 * MM, 'Agujeros del canto %s; el eje del agujero va a lo ancho de la pieza.' % txt)
    # canto lateral a la derecha
    lx = ox + L * esc + 26 * MM
    H3 = lambda p: (lx + p[1] * ex, oy + p[0] * esc)
    c.setFillColor(RELLENO)
    c.rect(lx, oy, E * ex, A * esc, fill=1, stroke=0)
    c.setFillColor(black)
    if t.get('aristas'):
        dibujar_aristas(c, t, (1, 2), H3, 0.25)
    else:
        c.rect(lx, oy, E * ex, A * esc)
    canto_u = agujeros_eje(t, 0)
    if canto_u:
        vs = unicos([0, A] + [h['a'] for h in canto_u])
        for a_, b_ in zip(vs, vs[1:]):
            cota(c, H3((b_, E)), H3((a_, E)), 4 * MM, fmt(b_ - a_), 5)
    # tabla de mecanizados
    filas = OrderedDict()
    nombres_lado = {1: {'min': 'canto inferior', 'max': 'canto superior'},
                    0: {'min': 'canto izquierdo', 'max': 'canto derecho'}}
    for k_, lista in ((1, canto_v), (0, canto_u)):
        for h in lista:
            if h['lado'] == 'pasante':
                d_ = 'pasante a lo %s' % ('ancho' if k_ == 1 else 'largo')
            elif h['lado'] == 'interno':
                d_ = 'interno, largo %s' % fmt(h['prof'])
            else:
                d_ = 'en el %s, prof. %s%s' % (nombres_lado[k_][h['lado']], fmt(h['prof']),
                                             ' (punta cónica)' if h['unico'] else '')
            kk = ('Agujero Ø%s en canto' % fmt(2 * h['r']), d_)
            filas[kk] = filas.get(kk, 0) + 1
    for h in agujeros:
        k = ('Agujero Ø%s' % fmt(2 * h['r']), desc_prof(h['z0'], h['z1'], E))
        filas[k] = filas.get(k, 0) + 1
    for r in ranuras:
        k = ('Calado oblongo %s × %s' % (fmt(r['ancho']), fmt(r['largo'])), desc_prof(r['z0'], r['z1'], E))
        filas[k] = filas.get(k, 0) + 1
    for z, cnt in sorted(rebajes.items()):
        k = ('Rebaje (ver detalle)', 'prof. %s' % fmt(z))
        filas[k] = filas.get(k, 0) + cnt
    if filas:
        yy = tabla_texto(c, x0 + 150 * MM, PAG_H - MARGEN - 4 * MM,
                         ['Mecanizado', 'Profundidad (desde la cara de los rebajes)' if rebajes else 'Profundidad',
                          'Cant.'], [[a, b, n_] for (a, b), n_ in filas.items()],
                         [52 * MM, 80 * MM, 14 * MM], alto=4.6 * MM, tam=7)
    c.setFont('Helvetica', 6.5)
    c.drawString(ox, cy - 9 * MM,
                 'Vista desde la cara %s, escala aprox. 1:%d. Abajo: cotas encadenadas entre centros%s. '
                 'Se dibujan todas las aristas, también las ocultas.' % (
                     'de los rebajes' if rebajes else 'principal',
                     round(1 / (esc / MM)), ' de los calados' if grandes else ' de agujeros'))
    c.showPage()
    n += 1
    if hay_detalle:
        Hoja(c, 'Pieza %s — detalle' % g['letra'], doc, n)
        detalle(c, t, grandes, agujeros, rebajes, ref,
                (MARGEN + 8 * MM, MARGEN + 22 * MM, W - 16 * MM, PAG_H - 2 * MARGEN - 30 * MM))
        c.showPage()
        n += 1
    return n


def detalle(c, t, grandes, agujeros, rebajes, ref, caja):
    """Ampliación de un calado con su rebaje y sus agujeros, acotada respecto
    del centro del calado."""
    E = t['medidas'][2]
    r0 = sorted(grandes, key=lambda r: (r['v'] < t['medidas'][1] / 2, r['u']))[0]
    # ventana: hasta la mitad de la distancia al calado vecino
    du = min([abs(r['u'] - r0['u']) for r in grandes
              if abs(r['u'] - r0['u']) > 1 and abs(r['v'] - r0['v']) < 1] or [r0['ancho'] * 3])
    dv = min([abs(r['v'] - r0['v']) for r in grandes if abs(r['v'] - r0['v']) > 1] or [r0['largo'] * 2])
    hu = du / 2 * 0.98
    hv = min(dv / 2 * 0.98, r0['largo'])
    ven = (r0['u'] - hu, r0['u'] + hu, r0['v'] - hv, r0['v'] + hv)
    # extensión real de lo que hay en la ventana
    pts = [local(t, q) for a in t.get('aristas', []) for q in a['pts']]
    pts = [q for q in pts if ven[0] <= q[0] <= ven[1] and ven[2] <= q[1] <= ven[3]]
    if not pts:
        return
    umin, umax = min(q[0] for q in pts), max(q[0] for q in pts)
    vmin, vmax = min(q[1] for q in pts), max(q[1] for q in pts)
    x, y, w, h = caja
    esc = min((w - 50 * MM) / (umax - umin), (h - 30 * MM) / (vmax - vmin), 2 * MM)
    escalas = [2, 1.5, 1, 0.5]
    esc = next((s * MM for s in escalas if s * MM <= esc), esc)
    ox = x + 30 * MM - (umin - r0['u']) * esc
    oy = y + 16 * MM - (vmin - r0['v']) * esc
    H = lambda p: (ox + (p[0] - r0['u']) * esc, oy + (p[1] - r0['v']) * esc)
    c.setFont('Helvetica-Bold', 10)
    c.drawString(x, y + h - 4 * MM, 'Detalle de un calado (todos iguales), escala %s' % (
        ('%s:1' % fmt(esc / MM)) if esc >= MM - 1e-6 else '1:%s' % fmt(MM / esc)))
    dibujar_aristas(c, t, (0, 1), H, 0.4, ventana=ven)
    # ejes del calado
    c.setStrokeColor(Color(0.6, 0.1, 0.1))
    c.setDash(4, 2)
    c.setLineWidth(0.3)
    c.line(*H((umin - 3, r0['v'])), *H((umax + 3, r0['v'])))
    c.line(*H((r0['u'], vmin - 3)), *H((r0['u'], vmax + 3)))
    c.setDash()
    c.setStrokeColor(black)
    # cotas: calado, extensión del rebaje, agujeros respecto del centro
    vq = r0['v'] - r0['largo'] / 4
    cota(c, H((r0['u'] + r0['ancho'] / 2, vq)), H((r0['u'] - r0['ancho'] / 2, vq)),
         0, fmt(r0['ancho']), 7)
    uq = r0['u'] + r0['ancho'] / 4
    cota(c, H((uq, r0['v'] - r0['largo'] / 2)), H((uq, r0['v'] + r0['largo'] / 2)),
         0, fmt(r0['largo']), 7)
    cota(c, H((umax, vmin)), H((umin, vmin)), 8 * MM, fmt(umax - umin), 7)
    cota(c, H((umin, vmin)), H((umin, vmax)), 8 * MM, fmt(vmax - vmin), 7)
    loc = [a for a in agujeros if ven[0] <= a['u'] <= ven[1] and ven[2] <= a['v'] <= ven[3]]
    us = unicos([umin, r0['u'], umax] + [a['u'] for a in loc])
    vs = unicos([vmin, r0['v'], vmax] + [a['v'] for a in loc])
    for a, b in zip(us, us[1:]):
        cota(c, H((a, vmax)), H((b, vmax)), 5 * MM, fmt(b - a), 6)
    for a, b in zip(vs, vs[1:]):
        cota(c, H((umax, b)), H((umax, a)), 5 * MM, fmt(b - a), 6)
    c.setFont('Helvetica', 7)
    yy = y + h - 14 * MM
    tx = x + 30 * MM + (umax - umin) * esc + 30 * MM
    lineas = ['Calado oblongo %s × %s: %s.' % (fmt(r0['ancho']), fmt(r0['largo']), desc_prof(r0['z0'], r0['z1'], E))]
    for z in sorted(rebajes):
        lineas.append('Rebaje a %s mm de profundidad.' % fmt(z))
    for a in loc:
        lineas.append('Agujero Ø%s: %s.' % (fmt(2 * a['r']), desc_prof(a['z0'], a['z1'], E)))
    vistas = OrderedDict((l, 1) for l in lineas)
    lineas = list(vistas)
    lineas.append('Profundidades medidas desde la cara %s.' % ('de los rebajes' if rebajes else 'vista'))
    lineas.append('Cotas en rojo punteado: ejes del calado.')
    for l in lineas:
        c.drawString(tx, yy, l)
        yy -= 4 * MM


def exportar_dxf(t, path):
    """DXF R12 de la cara principal: una capa por profundidad (Z0, Z4_5 …)
    para el que corte con CNC o haga plantillas."""
    E = t['medidas'][2]
    ref = cara_de_referencia(t)
    ent = []
    capas = set()
    for a in t.get('aristas', []):
        pl = [local(t, q) for q in a['pts']]
        if len(pl) < 2:
            continue
        zs = [abs(q[2] - ref) for q in pl]
        if max(zs) - min(zs) > 0.3:
            continue  # arista vertical: no aporta en planta
        capa = 'Z' + fmt(min(zs)).replace(',', '_')
        capas.add(capa)
        for p, q in zip(pl, pl[1:]):
            ent.append('0\nLINE\n8\n%s\n10\n%.3f\n20\n%.3f\n30\n0.0\n11\n%.3f\n21\n%.3f\n31\n0.0\n'
                       % (capa, p[0], p[1], q[0], q[1]))
    with open(path, 'w') as fh:
        fh.write('0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n')
        fh.write('0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n%d\n' % len(capas))
        for i, k in enumerate(sorted(capas)):
            fh.write('0\nLAYER\n2\n%s\n70\n0\n62\n%d\n6\nCONTINUOUS\n' % (k, (i % 6) + 1))
        fh.write('0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n')
        fh.write(''.join(ent))
        fh.write('0\nENDSEC\n0\nEOF\n')
    return sorted(capas)



def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('json')
    ap.add_argument('-o', '--salida', default='planos_carpintero.pdf')
    ap.add_argument('--arriba', choices=['y', 'z'], default='z',
                    help='eje vertical del modelo en Fusion (por defecto z)')
    ap.add_argument('--sin-contexto', action='store_true',
                    help='no dibujar en gris los cuerpos que no son tablas')
    ap.add_argument('--titulo', default=None)
    ap.add_argument('--material', default=None,
                    help='material para las piezas que en Fusion tienen el de por defecto (Steel)')
    ap.add_argument('--dxf', default=None, help='carpeta donde dejar un DXF por tipo de pieza')
    a = ap.parse_args()
    global ARRIBA
    ARRIBA = [0, 0, 1] if a.arriba == 'z' else [0, 1, 0]

    datos, tablas, otros = cargar(a.json)
    if not tablas:
        raise SystemExit('No hay tablas rectangulares en %s' % a.json)
    doc = a.titulo or datos.get('documento', 'Modelo')
    if a.material:
        for t in tablas:
            if t.get('material', '') in ('', 'Steel', 'Acero'):
                t['material'] = a.material
    grupos = agrupar(tablas)
    img = os.path.join(os.path.dirname(a.json), 'vista_iso.png')

    c = canvas.Canvas(a.salida, pagesize=(PAG_W, PAG_H))
    c.setTitle('Planos para carpintería — %s' % doc)
    hoja_lista(c, doc, grupos, 1, img)
    c.showPage()
    n = 2
    for g in grupos:
        n = hoja_pieza(c, doc, g, n)
    fh = None
    caras_frente = [t for t in tablas if t['nombre'].lower().startswith('frente')]
    if caras_frente:  # mirar desde el lado donde está la pieza "Frente"
        allc = [t['centro'] for t in tablas]
        cm = [sum(p[k] for p in allc) / len(allc) for k in range(3)]
        d = sub(caras_frente[0]['centro'], cm)
        k = max((0, 1, 2), key=lambda i: abs(d[i]) if ('xyz'[i] != a.arriba) else -1)
        fh = [0, 0, 0]
        fh[k] = 1 if d[k] > 0 else -1
    hoja_ensamble(c, doc, tablas, otros, a.arriba, n, not a.sin_contexto, fh)
    n = hoja_posiciones(c, doc, tablas, a.arriba, n + 1, fh)
    c.save()
    if a.dxf:
        os.makedirs(a.dxf, exist_ok=True)
        for g in grupos:
            nom = g['piezas'][0]['nombre'].replace(' ', '_')
            capas = exportar_dxf(g['piezas'][0], os.path.join(a.dxf, '%s_%s.dxf' % (g['letra'], nom)))
            print('  dxf %s_%s.dxf  capas: %s' % (g['letra'], nom, ' '.join(capas)))

    print('%d tablas en %d tipos; %d cuerpos que no son tablas (ignorados en la lista).'
          % (len(tablas), len(grupos), len(otros)))
    for g in grupos:
        print('  %-3s %8s × %8s × %6s  ×%d  %s' % (g['letra'], fmt(g['largo']), fmt(g['ancho']),
                                                fmt(g['espesor']), g['cantidad'], g['material']))
    print('->', a.salida)


if __name__ == '__main__':
    main()
