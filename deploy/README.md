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

## Entrar y recuperar la contraseña con Google

Es opcional. Hasta que se configura, los botones de Google no aparecen. Hay que registrar el juego en Google una vez, gratis:

1. Entra en <https://console.cloud.google.com/> y crea un proyecto, por ejemplo *Social Wars*.
2. En **Google Auth Platform** (o *Pantalla de consentimiento de OAuth*), pulsa *Comenzar*: nombre de la aplicación, tu
   correo y público **Externo**.
3. En **Público**, pulsa **Publicar aplicación**. Si queda en *Prueba*, solo entran las personas que añadas a mano. No pide
   verificación, porque el juego no solicita ni el nombre ni el correo.
4. En **Clientes**, crea un cliente de tipo **Aplicación web** y añade en *URI de redireccionamiento autorizados*, tal cual:
   `https://TU_DOMINIO/google/return`
5. Google muestra el **ID de cliente** y el **secreto**. En el servidor (el secreto lo pide aparte, y no se ve al escribirlo):

```bash
.venv/bin/python tools/manage_accounts.py google ID_DE_CLIENTE
```

No hace falta reiniciar. El secreto queda en `data/google.json`, que nunca se publica. Para dejar de usarlo, pon `off` en
lugar del ID.

Cada jugador vincula su cuenta al crear su imperio, o después en el menú ☰ del juego. Desde entonces puede entrar con Google,
y cambiar la contraseña con *Olvidé mi contraseña*. A quien no la vinculó se le da una nueva con `set-password`.

## Siempre activo

El servicio arranca con la máquina y vuelve solo si se cierra. Además, `social-war-ping` le pregunta cada 30 segundos si
responde: tras 3 fallos seguidos lo reinicia. Si lo paras a mano con `systemctl stop`, no lo toca. Para ver qué ha hecho:

```bash
sudo journalctl -u social-war-ping -n 20
```

Esto no evita que Oracle recupere las máquinas *Always Free* que considera inactivas. Sus condiciones están en
<https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm>.

## Administrador

Puede otorgar efectivo, oro, madera, petróleo y acero a cualquier jugador. Se crea una vez (pide la contraseña):

```bash
.venv/bin/python tools/manage_accounts.py create-admin Administrador
```

Entra por la página de siempre, con su nombre y contraseña, y llega a `https://TU_DOMINIO/admin`. El jugador recibe lo
otorgado al entrar o recargar el juego. Si se olvida la contraseña, se repite el comando.

## Copia de seguridad

Todo lo que importa está en `saves/` (partidas) y `data/` (cuentas, clave de sesión y datos de Google):

```bash
tar czf ~/social-war-$(date +%F).tar.gz saves data
```

## Si algo falla

| Síntoma | Causa probable |
| --- | --- |
| `curl` devuelve `000` en el dominio | El DNS apunta a otra IP: compara `dig +short DOMINIO` con la IP de la máquina |
| `502` | El servicio está parado: `sudo journalctl -u social-war -n 50` |
| Error de certificado | Puertos 80/443 cerrados o DNS recién cambiado: `sudo journalctl -u caddy -n 50` |
