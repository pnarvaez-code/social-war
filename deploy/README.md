# Desplegar en Oracle Cloud (OCI)

Para una máquina virtual con Ubuntu, systemd y [Caddy](https://caddyserver.com/docs/install) (que se ocupa del HTTPS).
Puede convivir con otros juegos o webs en el mismo Caddy.

## Instalar o actualizar

```bash
cd ~/social-war
git pull
bash deploy/install.sh TU_DOMINIO
```

El script instala las dependencias, crea el servicio `social-war`, lo reinicia, comprueba que responde, añade el dominio a
Caddy si falta y avisa si el DNS no apunta al servidor. Se puede repetir sin miedo: no toca las partidas.

## Requisitos en OCI

- Puertos **80** y **443** abiertos en la *Security List* (o NSG) de la red y en el cortafuegos del servidor.
  El 5055 **no** hace falta abrirlo.
- El dominio debe apuntar a la IP pública de la máquina.

## Cuentas

Quien entra por internet crea su imperio con nombre y contraseña. Para dar acceso a un imperio anterior a las cuentas,
o cambiar una contraseña olvidada:

```bash
.venv/bin/python tools/manage_accounts.py list
```

```bash
.venv/bin/python tools/manage_accounts.py set-password <USERID> <nombre de jugador>
```

## Copia de seguridad

Todo lo que importa está en `saves/` (partidas) y `data/` (cuentas y clave de sesión):

```bash
tar czf ~/social-war-$(date +%F).tar.gz saves data
```

## Si algo falla

| Síntoma | Causa probable |
| --- | --- |
| `curl` devuelve `000` en el dominio | El DNS apunta a otra IP: compara `dig +short DOMINIO` con la IP de la máquina |
| `502` | El servicio está parado: `sudo journalctl -u social-war -n 50` |
| Error de certificado | Puertos 80/443 cerrados o DNS recién cambiado: `sudo journalctl -u caddy -n 50` |
