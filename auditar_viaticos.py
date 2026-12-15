#!/usr/bin/env python3
"""SAVIA | Auditoría local. Solo SELECT de metadatos y lectura de binlogs MySQL 8.
Usar con python3 (sin sudo). Requiere sudo para los dos clientes de MySQL.
Interpreta el orden actual de columnas. Verificarlo si hubo cambios de esquema.
"""
import csv, os, re, subprocess, tempfile
from datetime import datetime
from collections import Counter, defaultdict
from pathlib import Path

TABLE = 'viaticos_solicitud_viatico'
FLAGS = ('complete','autorizar','autorizar2','pagada')
SAMPLE = {13712,14635,15459,15528}
START, END = '2026-12-11 00:00:00', '2026-12-16 00:00:00'
STAMP = re.compile(r'^#(\d{6})\s+(\d{1,2}:\d\d:\d\d)\s+server id')
ROW = re.compile(r'^### (UPDATE|INSERT INTO|DELETE FROM) `([^`]+)`\.`([^`]+)`')
COL = re.compile(r'^###\s+@(\d+)=(NULL|-?\d+)(?:\s|$)')
XID = re.compile(r'\bXid = (\d+)')
def metadata():
    sql = f"""SELECT TABLE_SCHEMA, ORDINAL_POSITION, COLUMN_NAME
    FROM information_schema.COLUMNS WHERE TABLE_NAME='{TABLE}'
    ORDER BY TABLE_SCHEMA,ORDINAL_POSITION"""
    data = subprocess.check_output(['sudo','/usr/bin/mysql','-NBe',sql], text=True)
    maps = defaultdict(dict)
    for line in data.splitlines():
        db,pos,name = line.split('\t')
        maps[db][int(pos)] = name
    if not maps:
        raise ValueError('No se localizó la tabla en este servidor.')
    for db, cols in maps.items():
        if not {'id',*FLAGS}.issubset(cols.values()):
            raise ValueError('Faltan columnas en '+db)
        print('Esquema', db, {k:v for k,v in cols.items() if v in ('id',*FLAGS)})
    return maps

def parse(lines, maps, filename):
    pending, rows = [], []
    db = mode = stamp = pos = None
    before, after = {}, {}
    def flush():
        if not db or not stamp or not START <= stamp < END:
            return
        if mode == 'UPDATE':
            if any(k not in before or k not in after for k in ('id',*FLAGS)):
                raise ValueError(f'Imagen incompleta en {filename}:{pos}. Revisar esquema.')
            changes = [f'{k}={before[k]}->{after[k]}' for k in FLAGS if before[k]!=after[k]]
            if not changes and int(before['id']) not in SAMPLE:
                return
        else:
            changes = [f'{k}={v}' for k,v in (before or after).items() if k in FLAGS]
        key = (before or after)['id']
        pending.append((db,stamp,filename,pos,int(key),mode,','.join(changes) or 'sin cambio de estado'))
    for line in lines:
        if line.startswith('###'):
            m = ROW.match(line)
            if m:
                flush()
                mode, schema, table = m.groups()
                db = schema if table == TABLE else None
                if db and db not in maps:
                    raise ValueError('Sin esquema actual para '+db)
                before, after = {}, {}
                target = before
            elif db and line.startswith('### SET'):
                target = after
            elif db and line.startswith('### WHERE'):
                target = before
            elif db:
                field = COL.match(line)
                if field:
                    name = maps[db].get(int(field[1]))
                    if name in ('id',*FLAGS):
                        target[name] = field[2]
            continue
        if db:
            flush()
            db = None
        if line.startswith('# at '):
            pos = line.split()[2]
        m = STAMP.match(line)
        if m:
            stamp = datetime.strptime(' '.join(m.groups()),'%y%m%d %H:%M:%S').isoformat(' ')
            xid = XID.search(line)
            if xid:
                rows.extend((*item,xid[1]) for item in pending)
                pending = []
            elif pending and re.search(r'\b(?:Anonymous_)?GTID\b',line,re.I):
                raise ValueError('Transacción sin Xid antes del siguiente GTID')
        if line.startswith('COMMIT') and pending:
            rows.extend((*item,'sin Xid') for item in pending)
            pending = []
    flush()
    if pending:
        print('AVISO:', filename, 'filas sin cierre de transacción visible, excluidas:',len(pending))
    return rows

def main():
    os.umask(0o077)
    maps = metadata()
    rows = []
    for n in range(341,347):
        file = f'binlog.{n:06d}'
        print('Leyendo',file,flush=True)
        cmd = ['sudo','-u','mysql','/usr/bin/env','TZ=America/Mexico_City',
               '/usr/bin/mysqlbinlog','--no-defaults','--verify-binlog-checksum',
               '--base64-output=DECODE-ROWS','-v','/var/lib/mysql/'+file]
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True,errors='replace') as p:
            rows.extend(parse(p.stdout,maps,file))
        if p.returncode:
            raise RuntimeError('Lectura fallida de '+file+'. No usar resultados parciales.')
    folder = Path(tempfile.mkdtemp(prefix='auditoria_viaticos_',dir=Path.home()))
    with (folder/'cambios.csv').open('x',newline='') as out:
        writer = csv.writer(out)
        writer.writerow(['base','hora_veracruz','archivo','posicion','id','operacion','estados','xid'])
        writer.writerows(rows)
    for db in maps:
        events = [r for r in rows if r[0]==db]
        falls = [r for r in events if 'complete=1->0' in r[6]]
        print('\nRESUMEN',db,'| filas reportadas',len(events))
        print('Cambios complete 1->0:',len(falls),'| IDs distintos:',len({r[4] for r in falls}))
        print('Transacciones con esos cambios:',len({(r[2],r[7]) for r in falls if r[7]!='sin Xid'}))
        print('Primer y último evento:',min((r[1] for r in falls),default='-'),max((r[1] for r in falls),default='-'))
        print('Patrones:',Counter(r[6] for r in falls))
        for r in events:
            if r[4] in SAMPLE:
                print('Muestra',r)
    print('Detalle privado:',folder/'cambios.csv')
if __name__ == '__main__':
    main()
