import calendar
from datetime import date, timedelta


def limites(hoy):
    ayer = hoy - timedelta(days=1)
    primero = hoy.replace(day=1)
    anterior = primero - timedelta(days=1)
    anual = date(hoy.year, 1, 1)
    previo = date(hoy.year-1, 1, 1)
    periodos = {
        "Año anterior": (previo, anual-timedelta(days=1)),
        "Últimos 12 meses completos": (primero.replace(year=hoy.year-1), anterior),
        "Mes anterior": (anterior.replace(day=1), anterior),
        "Últimos 7 días": (ayer-timedelta(days=6), ayer),
    }
    if hoy > anual:
        periodos = {"Este año": (anual, ayer), **periodos}
    for year in (hoy.year, hoy.year-1):
        for paso, etiqueta in ((3, "Trimestre"), (6, "Semestre")):
            for i in range(12//paso):
                mes = (i+1)*paso
                fin = date(year, mes, calendar.monthrange(year, mes)[1])
                if fin < hoy:
                    periodos[f"{etiqueta} {i+1} · {year}"] = (date(year, mes-paso+1, 1), fin)
    for nombre, rango in periodos.items():
        yield nombre, *(d.isoformat() for d in rango)
