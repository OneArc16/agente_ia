# Despliegue en VPS – Agentes IPS SISM

Guía para dejar funcionando en una VPS los procesos automáticos de IPS SISM. Todos son servicios de `systemd` que corren solos: no hay que dejar ninguna terminal abierta.

| Servicio | Proyecto | Cuándo corre | Qué hace |
|---|---|---|---|
| `sism-reporte-atenciones` | `reporte_atenciones/` | Días hábiles 08:00 | Correo con las atenciones del último día hábil + Excel |
| `sism-vacunacion` | `campana_sms/` | Todos los días 07:00 | Recordatorios de vacunación 7 días antes + estadísticas por EPS |
| `sism-demanda-inducida` | `demanda_inducida/` | Días hábiles 09:00; lunes 08:00 reporte | Invitación a la Valoración Integral por curso de vida (volumen según cupos libres, máx. 150/día; un correo por familia; máx. 3 al año) y reporte semanal de resultados |
| `sism-notificaciones-web` | `notificaciones/` | Siempre (web) | Página "¿No conoce a …? Dé clic aquí" |
| `sism-notificaciones-lista` | `notificaciones/` | Días hábiles 08:00 | Excel para SIAU con los correos reportados como equivocados |

No se despliegan: `recordatorios/` (pausado) y la campaña SMS de `campana_sms` (`python -m app.campana`), que se ejecuta a mano cuando Brevo active el envío de SMS.

> **Antes de empezar, lo más importante:** copiar las carpetas `data/` desde el equipo actual (paso 5). Ahí está el registro de a quién ya se le envió. Si la VPS arranca sin ese registro, **vuelve a escribirle a las mismas familias y pacientes**.

---

## 1. Requisitos

| Requisito | Detalle |
|---|---|
| Servidor | Ubuntu 24.04 LTS (trae Python 3.12), 1 vCPU, 1 GB RAM, 10 GB disco |
| Acceso a DNA Plus | El MySQL de DNA Plus debe aceptar conexiones desde la **IP pública de la VPS** (puerto 3306, firewall del servidor de base de datos) |
| Brevo | Agregar la **IP de la VPS** en Brevo → Configuración → Seguridad → **IP autorizadas** (si no, la API responde `unauthorized`) |
| DNS | Registro **A** del subdominio (ej. `notificaciones.sism.com.co`) apuntando a la IP de la VPS |
| Puertos | 22 (SSH), 80 y 443 abiertos hacia internet. 8090 **no** se abre: queda detrás de Caddy |
| Código | Acceso al repositorio en GitHub (hoy `JonDeev` no tiene permiso en `OneArc16/agente_ia`), o copiar la carpeta con `rsync` |

## 2. Preparar el servidor

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3.12 python3.12-venv git sqlite3 ufw
sudo timedatectl set-timezone America/Bogota

# Usuario sin privilegios que corre los servicios
sudo adduser --system --group --home /opt/sism sism

# Firewall
sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
```

## 3. Copiar el código

```bash
sudo -u sism git clone <url-del-repositorio> /opt/sism/agente_ia
# o, desde el equipo actual (sin .venv ni cachés):
# rsync -av --exclude '.venv' --exclude '__pycache__' --exclude '.pytest_cache' \
#   ~/agente_ia/ usuario@vps:/tmp/agente_ia/  &&  sudo mv /tmp/agente_ia /opt/sism/ && sudo chown -R sism:sism /opt/sism
```

## 4. Instalar cada proyecto

```bash
cd /opt/sism/agente_ia
for p in notificaciones reporte_atenciones campana_sms demanda_inducida; do
  sudo -u sism python3.12 -m venv $p/.venv
  sudo -u sism $p/.venv/bin/pip install -q --upgrade pip
  sudo -u sism $p/.venv/bin/pip install -q -e "$p"
done
# Los que envían correos a pacientes usan el paquete de notificaciones
for p in campana_sms demanda_inducida; do
  sudo -u sism $p/.venv/bin/pip install -q -e notificaciones
done
```

## 5. Copiar el estado (registros de envío)

Desde el equipo actual, **con los servicios detenidos allá**:

```bash
rsync -av ~/agente_ia/campana_sms/data/        usuario@vps:/tmp/sism-data/campana_sms/
rsync -av ~/agente_ia/demanda_inducida/data/   usuario@vps:/tmp/sism-data/demanda_inducida/
rsync -av ~/agente_ia/notificaciones/data/     usuario@vps:/tmp/sism-data/notificaciones/
```

En la VPS:

```bash
for p in campana_sms demanda_inducida notificaciones; do
  sudo mkdir -p /opt/sism/agente_ia/$p/data
  sudo cp -a /tmp/sism-data/$p/. /opt/sism/agente_ia/$p/data/
done
sudo chown -R sism:sism /opt/sism/agente_ia && rm -rf /tmp/sism-data
```

| Archivo | Para qué sirve |
|---|---|
| `campana_sms/data/registro_sms.sqlite3` | Recordatorios de vacunación ya enviados, reportes diarios enviados, SMS |
| `demanda_inducida/data/registro_demanda.sqlite3` | Invitaciones ya enviadas (paso de la secuencia, id de Brevo) |
| `notificaciones/data/notificaciones.sqlite3` | Correos reportados como equivocados, bajas voluntarias y log de contactos de todas las campañas (tope semanal). **Debe ser el mismo archivo** para `campana_sms` y `demanda_inducida` (`NOTIFICACIONES_DB_PATH`) |

## 6. Configuración (`.env` y destinatarios)

Copiar los `.env` y los `destinatarios.txt` del equipo actual (no están en git) y ajustar:

```bash
for p in reporte_atenciones campana_sms demanda_inducida notificaciones; do
  sudo chmod 600 /opt/sism/agente_ia/$p/.env && sudo chown sism:sism /opt/sism/agente_ia/$p/.env
done
```

| Variable | Valor en la VPS |
|---|---|
| `DRY_RUN` | Dejar `true` hasta terminar la verificación (paso 9) |
| `NOTIFICACIONES_URL` (`campana_sms`, `demanda_inducida`) | `https://notificaciones.sism.com.co` |
| `NOTIFICACIONES_DB_PATH` (los tres) | `/opt/sism/agente_ia/notificaciones/data/notificaciones.sqlite3` |
| `NOTIFICACIONES_SECRETO` (los tres) | **El mismo de hoy.** Cambiarlo invalida los enlaces de los correos ya enviados |
| `ATENCIONES_DATABASE_URL`, claves de Brevo, remitentes, banners | Los mismos de hoy |

Destinatarios (un correo por línea):

| Archivo | Quién lo recibe |
|---|---|
| `reporte_atenciones/destinatarios.txt` | Reporte diario de atenciones |
| `campana_sms/destinatarios.txt` | Estadísticas diarias de vacunación |
| `notificaciones/destinatarios.txt` | Lista de correos equivocados (SIAU) |
| `demanda_inducida/destinatarios.txt` | Reporte semanal de resultados de demanda inducida (lunes) |

## 7. HTTPS para la página de notificaciones (Caddy)

```bash
sudo apt install -y caddy
sudo cp /opt/sism/agente_ia/deploy/caddy/Caddyfile /etc/caddy/Caddyfile
# Editar el dominio si no es notificaciones.sism.com.co
sudo systemctl reload caddy
# Reinicio automático si Caddy se cae (el paquete no lo trae)
sudo install -D -m 644 /opt/sism/agente_ia/deploy/caddy/restart.conf /etc/systemd/system/caddy.service.d/restart.conf
sudo systemctl daemon-reload
```

Caddy obtiene y renueva el certificado solo (el DNS del paso 1 debe estar apuntando ya a la VPS).

## 8. Instalar los servicios

```bash
sudo cp /opt/sism/agente_ia/deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sism-notificaciones-web sism-notificaciones-lista \
  sism-reporte-atenciones sism-vacunacion sism-demanda-inducida
systemctl --no-pager status 'sism-*' | grep -E 'sism-|Active'
```

Respaldo diario del estado (23:30, 30 días de retención):

```bash
sudo cp /opt/sism/agente_ia/deploy/backup.sh /usr/local/bin/sism-backup && sudo chmod 750 /usr/local/bin/sism-backup
echo '30 23 * * * sism /usr/local/bin/sism-backup' | sudo tee /etc/cron.d/sism-backup
sudo mkdir -p /var/backups/sism && sudo chown sism:sism /var/backups/sism
```

## 9. Verificar (todavía con `DRY_RUN=true`)

```bash
cd /opt/sism/agente_ia
curl -s https://notificaciones.sism.com.co/health                    # {"status":"ok"}
sudo -u sism bash -c 'cd reporte_atenciones && .venv/bin/python -m app.jobs --once'
sudo -u sism bash -c 'cd campana_sms && .venv/bin/python -m app.vacunacion.job --once'
sudo -u sism bash -c 'cd demanda_inducida && .venv/bin/python -m app.job --once'
sudo -u sism bash -c 'cd notificaciones && .venv/bin/python -m notificaciones.job --once'
```

- [ ] `/health` responde por HTTPS y la raíz muestra la página de SISM.
- [ ] Cada `--once` termina sin `ALERT` y con conteos parecidos a los del equipo actual.
- [ ] Vacunación muestra `ya_enviados` > 0 (prueba de que el registro del paso 5 se copió).
- [ ] Ningún error `unauthorized` de Brevo (IP autorizada) ni de conexión a MySQL.

## 10. Pasar a producción

1. Detener los procesos en el equipo actual (para que no envíen dos veces).
2. En la VPS, poner `DRY_RUN=false` en los cuatro `.env`.
3. `sudo systemctl restart 'sism-*'`
4. Enviar una vista previa y hacer clic en "Dé clic aquí" **desde un celular**: debe abrir `https://notificaciones.sism.com.co/r/…`.

## 11. Operación diaria

| Tarea | Cómo |
|---|---|
| Ver logs de un servicio | `journalctl -u sism-vacunacion -n 100 --no-pager` |
| Buscar alertas | `journalctl -u 'sism-*' --since today \| grep ALERT` |
| Correos enviados y rebotes | Brevo → Transaccional → Email → Registros (etiquetas `vacunacion`, `demanda-inducida`, `reporte-atenciones`, `notificaciones`) |
| Cambiar destinatarios | Editar el `destinatarios.txt` correspondiente (vale desde el próximo envío, sin reiniciar) |
| Cambiar un `.env` | Editar y `sudo systemctl restart <servicio>` |
| Actualizar el código | `git pull` y `sudo systemctl restart 'sism-*'` |
| Festivos nuevos de Colombia | `for p in */.venv; do $p/bin/pip install -U holidays; done` y reiniciar |
| Restaurar un respaldo | Detener el servicio, copiar el archivo de `/var/backups/sism/<fecha>/` a su carpeta `data/`, iniciar |

## 12. Volver atrás

`sudo systemctl stop 'sism-*'` detiene todo de inmediato. Para pausar solo los envíos sin detener los servicios, poner `DRY_RUN=true` en el `.env` correspondiente y reiniciar ese servicio.
