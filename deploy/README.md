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

## Recuperar la contraseña por correo

Es opcional. Los mensajes salen de una cuenta de Gmail, mejor una solo para el juego. Esa cuenta necesita:

1. **Verificación en dos pasos** activada: <https://myaccount.google.com/signinoptions/two-step-verification>
2. Una **contraseña de aplicación** (16 letras): <https://myaccount.google.com/apppasswords>

En el servidor, con tu Gmail y la dirección del juego. Pide la contraseña de aplicación, que no se ve al escribirla, manda un
mensaje de prueba y solo la guarda si Google la acepta:

```bash
.venv/bin/python tools/manage_accounts.py mail TU_CORREO@gmail.com https://TU_DOMINIO
```

No hace falta reiniciar. Queda en `data/mail.json`, que solo puede leer tu usuario y nunca se publica. Los enlaces llevan
siempre la dirección que escribes ahí. Para dejar de usarlo: `manage_accounts.py mail off`.

Las cuentas de antes no tienen correo. Cada jugador añade el suyo en el menú ☰ (*Correo para recuperar la contraseña*) y lo
confirma con un enlace; los nuevos pueden escribirlo al crear su imperio. Si alguien ya perdió su contraseña, puedes ponerle tú
el correo, si estás seguro de que es suyo (el `USERID` sale con `list`):

```bash
.venv/bin/python tools/manage_accounts.py email <USERID> <correo>
```

El enlace dura 1 hora y sirve una vez. Al cambiar la contraseña se cierran las sesiones abiertas. La cuenta de administrador
no se recupera así, sino con `create-admin`. Límites: 5 peticiones cada 15 minutos por conexión, 3 mensajes por hora a cada
dirección y 300 al día en total. Para ver si salieron: `sudo journalctl -u social-war -n 100 | grep MAIL`.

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

Todo lo que importa está en `saves/` (partidas) y `data/` (cuentas, clave de sesión y datos de Google y del
correo). `install.sh` guarda una copia en `~/social-war-backups` antes de cada actualización. Para hacer otra a mano:

```bash
tar czf ~/social-war-$(date +%F).tar.gz saves data
```

## Si algo falla

| Síntoma | Causa probable |
| --- | --- |
| `curl` devuelve `000` en el dominio | El DNS apunta a otra IP: compara `dig +short DOMINIO` con la IP de la máquina |
| `502` | El servicio está parado: `sudo journalctl -u social-war -n 50` |
| Error de certificado | Puertos 80/443 cerrados o DNS recién cambiado: `sudo journalctl -u caddy -n 50` |

# Desplegar en Fly.io

`fly.toml` y `Dockerfile` ya lo tienen todo: una máquina de 256 MB en São Paulo, siempre encendida, y un disco de 1 GB
(`social_war_data`) para las partidas y las cuentas. Sin ese disco el juego no arranca, porque se perdería todo en el
siguiente despliegue.

1. En <https://fly.io/dashboard>, *Launch an App* → *Launch from GitHub*, y elige este repositorio y la rama `main`.
2. Comprueba que pone el puerto **8080** y **256 MB**. El primer despliegue crea el disco.
3. El juego queda en `https://NOMBRE_DE_LA_APP.fly.dev/`. Si cambias el nombre, cámbialo también en `fly.toml`.

- **Una sola máquina**: las partidas están en su memoria. Con dos, cada una tendría las suyas. No uses `fly scale count 2`.
- Las herramientas se usan dentro de la máquina, con [flyctl](https://fly.io/docs/flyctl/install/):

```bash
fly ssh console --app social-war --pty -C "python /app/tools/manage_accounts.py create-admin Administrador"
```

- Google y el correo se configuran igual que arriba, con la dirección de Fly.
- Fly cobra lo que pase de lo incluido en el plan. Conviene mirar *Billing* la primera semana.
