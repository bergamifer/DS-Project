# Exporta la geometría del diseño activo para armar la lista de cortes.
# Cada cuerpo visible se guarda en JSON. Los que son prismas rectangulares
# (6 caras planas, volumen = largo x ancho x espesor) quedan marcados como
# "tabla" con su centro, sus tres ejes y sus tres medidas, en mm.
# Además saca capturas del modelo desde vistas estándar.
import adsk.core, adsk.fusion, traceback, json, os, math

SALIDA = os.path.expanduser('~/STM32CubeIDE/DS-Firmware/hardware/mueble/datos')


def v(p):
    return [p.x * 10.0, p.y * 10.0, p.z * 10.0]  # cm -> mm


def norm(a):
    n = math.sqrt(sum(x * x for x in a))
    return [x / n for x in a] if n else a


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def aristas(body):
    out = []
    for e in body.edges:
        g = e.geometry
        d = {'tipo': g.objectType.split('::')[-1]}
        try:
            ev = e.evaluator
            ok, p0, p1 = ev.getParameterExtents()
            ok, pts = ev.getStrokes(p0, p1, 0.005)
            d['pts'] = [v(q) for q in pts]
        except Exception:
            d['pts'] = []
        if hasattr(g, 'center') and hasattr(g, 'radius'):
            d['centro'] = v(g.center)
            d['radio'] = g.radius * 10.0
        out.append(d)
    return out


def planos(body):
    out = []
    for f in body.faces:
        if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
            n = f.geometry.normal
            out.append({'normal': norm([n.x, n.y, n.z]), 'area_mm2': f.area * 100.0,
                        'punto': v(f.pointOnFace)})
    return out


def analizar(body, ruta):
    verts = [v(vx.geometry) for vx in body.vertices]
    bb = body.boundingBox
    d = {
        'nombre': body.name,
        'ruta': ruta,
        'material': body.material.name if body.material else '',
        'volumen_mm3': body.volume * 1000.0,
        'caras': body.faces.count,
        'bbox': [v(bb.minPoint), v(bb.maxPoint)],
        'tabla': False,
        'aristas': aristas(body),
        'planos': planos(body),
    }
    if body.faces.count != 6 or not verts:
        return d
    normales = []
    for f in body.faces:
        if f.geometry.surfaceType != adsk.core.SurfaceTypes.PlaneSurfaceType:
            return d
        n = f.geometry.normal
        normales.append(norm([n.x, n.y, n.z]))
    ejes = []
    for n in normales:
        if all(abs(dot(n, e)) < 0.999 for e in ejes):
            ejes.append(n)
    if len(ejes) != 3:
        return d
    if max(abs(dot(ejes[i], ejes[j])) for i in range(3) for j in range(i + 1, 3)) > 1e-3:
        return d
    medidas, centro_l = [], []
    for e in ejes:
        pr = [dot(p, e) for p in verts]
        medidas.append(max(pr) - min(pr))
        centro_l.append((max(pr) + min(pr)) / 2)
    vol = medidas[0] * medidas[1] * medidas[2]
    if abs(vol - d['volumen_mm3']) > 0.005 * vol:
        return d
    centro = [sum(centro_l[i] * ejes[i][k] for i in range(3)) for k in range(3)]
    d.update(tabla=True, ejes=ejes, medidas=medidas, centro=centro)
    return d


def run(context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        root = design.rootComponent
        cuerpos = []
        for b in root.bRepBodies:
            if b.isVisible and b.isSolid:
                cuerpos.append(analizar(b, root.name))
        for occ in root.allOccurrences:
            if not occ.isVisible:
                continue
            for b in occ.bRepBodies:  # proxies: ya vienen en coordenadas del ensamble
                if b.isVisible and b.isSolid:
                    cuerpos.append(analizar(b, occ.fullPathName))
        os.makedirs(SALIDA, exist_ok=True)
        with open(os.path.join(SALIDA, 'cuerpos.json'), 'w') as fh:
            json.dump({'version': 2, 'documento': app.activeDocument.name,
                       'unidades': design.unitsManager.defaultLengthUnits,
                       'cuerpos': cuerpos}, fh, indent=1, ensure_ascii=False)

        vp = app.activeViewport
        cam0 = vp.camera
        vistas = [('iso', adsk.core.ViewOrientations.IsoTopRightViewOrientation),
                  ('frente', adsk.core.ViewOrientations.FrontViewOrientation),
                  ('superior', adsk.core.ViewOrientations.TopViewOrientation),
                  ('derecha', adsk.core.ViewOrientations.RightViewOrientation)]
        for nombre, orient in vistas:
            cam = vp.camera
            cam.viewOrientation = orient
            cam.isFitView = True
            cam.isSmoothTransition = False
            vp.camera = cam
            adsk.doEvents()
            vp.refresh()
            vp.saveAsImageFile(os.path.join(SALIDA, 'vista_%s.png' % nombre), 2400, 1600)
        cam0.isSmoothTransition = False
        vp.camera = cam0

        n_tablas = sum(1 for c in cuerpos if c['tabla'])
        ui.messageBox('Listo: %d cuerpos, %d tablas rectangulares.\n%s' % (len(cuerpos), n_tablas, SALIDA))
    except Exception:
        ui.messageBox('Error:\n' + traceback.format_exc())
