#!/bin/bash
# Publica (o actualiza) sfactura. Se puede lanzar las veces que haga falta; nunca toca los datos
# (la base SBD embebida vive en /srv/sfactura/datos, del usuario «sfactura»).
#   sudo bash despliegue/desplegar.sh
set -euo pipefail

DOMINIO=sfactura.serenaesteve.com
IP_SERVIDOR=82.165.244.40
PUERTO=8114
ORIGEN=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DIR=$ORIGEN/despliegue

# 0. Lo que necesita: los paquetes de Python del sistema, el OCR y el modelo de Ollama (nunca el 14b)
for mod in cryptography PIL qrcode; do
  python3 -c "import $mod" 2>/dev/null || { echo "✕ falta el módulo $mod de Python (python3-cryptography, python3-pil, python3-qrcode)" >&2; exit 1; }
done
command -v tesseract >/dev/null || { echo "✕ falta Tesseract: apt install tesseract-ocr tesseract-ocr-spa" >&2; exit 1; }
tesseract --list-langs 2>/dev/null | grep -qx spa || { echo "✕ falta el español de Tesseract: apt install tesseract-ocr-spa" >&2; exit 1; }
command -v pdftotext >/dev/null && command -v pdftoppm >/dev/null || { echo "✕ faltan las utilidades de PDF: apt install poppler-utils" >&2; exit 1; }
command -v heif-convert >/dev/null || echo "· sin heif-convert: las fotos HEIC del iPhone no se leerán (apt install libheif-examples)"
ollama list | grep -q "^qwen2.5:7b" || { echo "✕ falta el modelo qwen2.5:7b en Ollama: ollama pull qwen2.5:7b" >&2; exit 1; }

# 1. El usuario y las carpetas: el código es de root y solo lectura; los datos, solo de «sfactura»
id sfactura >/dev/null 2>&1 || useradd --system --home-dir /srv/sfactura --shell /usr/sbin/nologin sfactura
install -d -o root -g sfactura -m 750 /srv/sfactura /srv/sfactura/app
install -d -o sfactura -g sfactura -m 700 /srv/sfactura/datos
rsync -a --delete --chown=root:sfactura --chmod=D750,F640 --exclude __pycache__ \
  "$ORIGEN/servidor.py" "$ORIGEN/api" "$ORIGEN/sbd" "$ORIGEN/web" /srv/sfactura/app/

# 2. El servicio (crea la base y aplica las migraciones al arrancar)
install -m 644 "$DIR/sfactura.service" /etc/systemd/system/sfactura.service
systemctl daemon-reload
systemctl enable sfactura.service >/dev/null 2>&1
systemctl restart sfactura.service
sleep 2
systemctl is-active sfactura.service
echo "Servicio: $(curl -s -o /dev/null -m 5 -w '%{http_code}' http://127.0.0.1:$PUERTO/api/estado) en /api/estado"

# 3. Apache en el 80 (redirección y Let's Encrypt)
install -m 644 "$DIR/sfactura.conf" /etc/apache2/sites-available/sfactura.conf
a2ensite -q sfactura.conf

IP_DOMINIO=$(dig +short A "$DOMINIO" @1.1.1.1 | tail -1)
IPV6_DOMINIO=$(dig +short AAAA "$DOMINIO" @1.1.1.1 | tail -1)
if [ "$IP_DOMINIO" != "$IP_SERVIDOR" ] || [ -n "$IPV6_DOMINIO" ]; then
  apache2ctl -t 2>&1 | tail -1 && systemctl reload apache2
  echo "FALTA EL DNS: $DOMINIO apunta a ${IP_DOMINIO:-nada}${IPV6_DOMINIO:+ y a la IPv6 $IPV6_DOMINIO}; tiene que ser un A con $IP_SERVIDOR y sin AAAA."
  exit 0
fi
apache2ctl -t 2>&1 | tail -1
systemctl reload apache2
if [ ! -e "/etc/letsencrypt/live/$DOMINIO/fullchain.pem" ]; then
  certbot certonly --webroot -w /var/www/acme -d "$DOMINIO" --non-interactive --keep-until-expiring --deploy-hook "systemctl reload apache2"
fi

# 4. HTTPS
install -m 644 "$DIR/sfactura-ssl.conf" /etc/apache2/sites-available/sfactura-ssl.conf
a2ensite -q sfactura-ssl.conf
apache2ctl -t 2>&1 | tail -1
systemctl reload apache2
sleep 1
echo "Publicado: https://$DOMINIO → $(curl -s -o /dev/null -m 10 --resolve "$DOMINIO:443:$IP_SERVIDOR" -w '%{http_code}' "https://$DOMINIO/")"
