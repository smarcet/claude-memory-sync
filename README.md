# Claude Memory Sync 1.2.1

Plugin independiente de Claude Code para sincronizar la **memoria automática nativa** de proyectos Git y reglas globales autorizadas explícitamente, más snapshots de sesiones cifrados opcionales, entre Ubuntu y macOS mediante un repositorio privado de GitHub. No utiliza MCP, embeddings, servidores adicionales ni modelos de IA.

## Retomar la última sesión en 1.2.1

Con las sesiones ya habilitadas, abrí la terminal en el proyecto de destino y ejecutá un solo comando.

```bash
memory-sync sessions resume --latest
```

El plugin actualiza el clon privado, elige la última sesión sincronizada de ese proyecto y la abre en Claude como una continuación independiente. El proceso de recuperación deja intactos la rama y los archivos del proyecto. Si el commit guardado difiere del local, muestra ambas revisiones y continúa. Revisá el estado actual antes de pedir cambios. Si preferís bloquear la recuperación por una diferencia de revisiones, agregá `--strict-revision`.

Si ya tenés la 1.2.0, [actualizá la instalación existente](#actualizar-una-instalación-existente). Mantené tu clave, las autorizaciones y el wrapper. La versión 1.2.1 lee las sesiones anteriores sin migrarlas.

## Requisitos

- Claude Code con soporte de plugins y hooks (verificar `claude --version`).
- Git, Python 3.9+ y Bash (Ubuntu y macOS).
- Autenticación GitHub mediante SSH ya configurada, sin necesidad de escribir contraseñas en cada operación. Verificá `ssh -T git@github.com` desde cada equipo. HTTPS con un credential helper también funciona; no incluyas tokens en URLs.
- Un repositorio **privado, inicializado con un README**. En GitHub, New repository → Private → Add a README. Ejemplo: `github.com/TU_USUARIO/claude-memory`.
- Autorización para guardar las memorias de los proyectos en ese destino. Las memorias pueden contener información de terceros incluso si no incluyen credenciales. No utilices un repo personal para datos corporativos sin autorización.

## Instalación (en cada máquina)

Descomprimí el ZIP y entrá en el directorio `claude-memory-sync`. Ejecutá:

```bash
bash install.sh \
  --remote git@github.com:TU_USUARIO/claude-memory.git \
  --root "$HOME/git" \
  --authorize-all \
  --confirm-private
```

En macOS, reemplazá `"$HOME/git"` si tenés tus repositorios en otra carpeta. Se pueden indicar varios `--root`.

`--authorize-all` autoriza **todos los repositorios presentes y futuros** debajo de las raíces elegidas; no autoriza subir código ni transcripts por sí solo: solo memorias Markdown. Las sesiones requieren otra autorización explícita. `--confirm-private` afirma que verificaste que el destino es privado. Si el comando opcional `gh` está disponible y autenticado, se intenta verificar la visibilidad, y si se detecta que es público se rechaza la instalación. Si no se puede verificar, se depende de tu confirmación. Si luego cambiás la visibilidad del repositorio, suspendé primero el plugin.

Para limitarlo a repos específicos, reemplazá `--authorize-all` por uno o más `--allow git@github.com:ORGANIZACION/REPO.git`. No se inventan permisos corporativos.

El instalador crea un clon local en `~/.local/share/claude-memory-sync/repo`, copia un marketplace local y ejecuta los comandos oficiales `claude plugin marketplace add` y `claude plugin install ... --scope user`. No sube memorias durante el setup. Reiniciá Claude Code. Verificá `claude plugin list` y `/hooks` dentro de una sesión real (también la que inicia QualityLayer). Si la política de Claude impide marketplace local, no la deshabilites.

**No modifica manualmente** `~/.claude/settings.json`, `CLAUDE.md`, `autoMemoryDirectory`, ni la configuración de los repositorios de trabajo. Claude Code registra el plugin en sus archivos propios al instalarlo. No commits en los repos de desarrollo.

## Actualizar una instalación existente

En cada equipo, esperá a que termine el envío de la última conversación y cerrá Claude Code. Descomprimí la versión 1.2.1 en una carpeta nueva y ejecutá estos comandos desde el directorio que contiene `install.sh`.

```bash
bash install.sh --upgrade
memory-sync version
claude plugin list
```

Comprobá que la CLI y el plugin instalado indiquen **1.2.1**. La actualización reutiliza el marketplace, el clon, las raíces, las reglas autorizadas, los permisos de sesiones y la identidad de cada equipo. Los hooks son los mismos de la 1.2.0. No repitas `init` ni `sessions enable` si las sesiones ya funcionan.

Si falla la actualización del marketplace local después de copiar el código, revisá el error y el resultado de `claude plugin list`. Para reinstalar únicamente este plugin en un marketplace ya actualizado, usá `claude plugin uninstall memory-sync@local-memory-sync --scope user` seguido de `claude plugin install memory-sync@local-memory-sync --scope user`.

El instalador crea un wrapper real en `~/.local/bin/memory-sync` si no existe, o corrige el symlink directo al CLI antiguo. Si existe otro wrapper, no lo sobrescribe. Si el comando no aparece en PATH, agregá `export PATH="$HOME/.local/bin:$PATH"` a `~/.bashrc` (Ubuntu) o `~/.zshrc` (macOS). Alternativa que evita problemas de PATH:

```bash
CLI="$HOME/.local/share/claude-memory-sync/marketplace/plugins/memory-sync/scripts/cli.sh"
bash "$CLI" version
```

### Autorizar solo reglas propias

Por defecto la lista global está vacía en cada equipo. Se autoriza cada **nombre exacto** de un archivo Markdown en `~/.claude/rules/` (o `$CLAUDE_CONFIG_DIR/rules/`). No se aceptan globs, subdirectorios, rutas ni enlaces simbólicos. El repositorio remoto no puede autorizar nuevos nombres.

Ejemplo para reglas propias. Confirmá antes que los archivos te pertenezcan y que puedas guardarlos en ese destino. Dejá fuera las reglas que administra Quality Layer.

```bash
memory-sync rules allow \
  dependency-versions.md \
  pr-scope-infra-separation.md \
  pr-description-ticket-ref.md \
  always-link-references.md \
  ask-before-touching-code.md
memory-sync rules status
memory-sync rules sync
```

Repetí exactamente la autorización en la segunda máquina (incluso si todavía no tiene esos archivos). A partir de ahí, los hooks sincronizan automáticamente. Claude Code carga reglas globales desde su directorio nativo: no hace falta editar `CLAUDE.md` ni `AGENTS.md`. Si una regla fue importada durante SessionStart, reiniciá Claude para asegurar que el contenido actualizado se cargue.

**Rutas portables entre Ubuntu y macOS.** Antes de compartir una regla, revisá las rutas absolutas específicas de una máquina. Usá referencias como `$HOME/git` o `~/git` cuando la estructura sea igual en ambos sistemas. El plugin copia el archivo sin transformar instrucciones ni rutas. Los proyectos se clonan por separado.

En el repo privado se guardan las reglas en `global/rules/<nombre>.md`. No se sincronizan los archivos raíz `CLAUDE.md`, `AGENTS.md`, `RTK.md`, settings ni las reglas genéricas instaladas por Quality Layer, salvo que el operador autorice erróneamente una de ellas. No es posible inferir quién es propietario de un archivo por su nombre; **autorizá únicamente archivos de tu propiedad**. Las instrucciones de ambos plugins pueden tener conflictos semánticos, que no se detectan automáticamente.

### Conflictos de reglas globales

- Primer encuentro con dos archivos diferentes: conflicto, no se pisa ninguno.
- Con estado común y cambios en un solo lado: sincronización bidireccional con backup local.
- Cambios diferentes en ambos lados: conflicto y snapshots locales.
- Borrado posterior a la primera sincronización: conflicto; no se elimina la regla del otro equipo ni se restaura automáticamente. Elegí explícitamente la copia que todavía existe.
- Excluir un nombre detiene la sincronización en ese equipo, no borra la regla ni su historia remota. Una posterior autorización empieza con una comparación nueva.

```bash
memory-sync rules sync --file dependency-versions.md --prefer local
# O, solo tras revisar ambas versiones:
memory-sync rules sync --file dependency-versions.md --prefer remote
memory-sync rules exclude dependency-versions.md
```

No elimines datos de terceros manipulando el historial Git automáticamente. Los backups y conflictos se guardan localmente bajo `~/.local/share/claude-memory-sync/conflicts/`. El filtro de secretos no detecta todo; revisá los datos antes de autorizarlos.

### Comprobar sin interferir con Quality Layer

1. Antes de la actualización, anotá la salida de `claude plugin list` y revisá `/hooks` desde Claude.
2. Tras instalar 1.2, autorizá únicamente una regla nueva de prueba, por ejemplo `memory-sync-smoke.md` con texto neutro, no instrucciones de comportamiento.
3. Ejecutá `memory-sync rules sync`, verificá el archivo remoto bajo `global/rules/` y un working tree limpio en el clon.
4. En la otra máquina autorizá el mismo nombre y ejecutá `memory-sync rules sync`. Verificá el contenido, editá la regla y repetí la sincronización.
5. Comprobá que los hooks de Quality Layer siguen presentes y que un flujo normal de revisión funciona. El plugin no modifica sus hooks ni sus archivos no autorizados. Las pruebas locales no sustituyen esta comprobación.
6. Excluí la regla de prueba en ambos equipos cuando termines; esto no borra el archivo local ni del historial.

## Sesiones compartidas y cifradas

**Deshabilitado por defecto incluso si ya autorizaste todos los proyectos para sus memorias.** Los transcripts completos pueden contener datos de clientes, código, resultados de herramientas, contraseñas, rutas y mensajes. Confirmá que podés almacenar ese material cifrado en tu repositorio privado. No se hace un volcado de todas las conversaciones históricas. Se publican automáticamente las sesiones autorizadas a medida que Claude las usa.

### 1. Instalar age en cada máquina

Ubuntu:

```bash
sudo apt update
sudo apt install age
```

macOS (con Homebrew):

```bash
brew install age
```

Verificá `age --version`, `command -v age-keygen` y que ambos estén en el PATH desde el cual se inicia Claude. Se admiten identidades nativas age X25519 y post-cuánticas; para las segundas necesitás age 1.3+ en ambos equipos. Si generás una identidad con una versión antigua de Ubuntu, age moderno también admite las identidades X25519.

### 2. Generar UNA identidad, solo en el primer equipo

```bash
umask 077
mkdir -p "$HOME/.config/claude-memory-sync"
chmod 700 "$HOME/.config/claude-memory-sync"
age-keygen -o "$HOME/.config/claude-memory-sync/session.agekey"
chmod 600 "$HOME/.config/claude-memory-sync/session.agekey"
```

No ejecutes age-keygen de nuevo si el archivo existe. Guardá un backup seguro del archivo. **Nunca lo subas a GitHub, ni siquiera a un repo privado, ni lo pegues en un chat.** Copiá esa misma identidad al otro equipo mediante un canal seguro (por ejemplo SCP sobre SSH/Tailscale a una carpeta privada; verificá la identidad del host). En la segunda máquina prepará el directorio privado y dejá el archivo con permisos 600. No copies el config.json del plugin: cada máquina necesita un identificador de dispositivo distinto.

### 3. Autorizar sesiones

Para un proyecto de prueba:

```bash
memory-sync sessions enable \
  --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --allow git@github.com:ORGANIZACION/REPO-DE-PRUEBA.git \
  --confirm-sensitive
```

Para todos los proyectos ya autorizados en el plugin (incluidos futuros repos bajo raíces autorizadas si así configuraste la memoria):

```bash
memory-sync sessions enable \
  --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --authorize-all \
  --confirm-sensitive
memory-sync sessions status
```

Repetí la autorización en macOS con la misma identidad. Las restricciones por raíz y exclusiones de la memoria siguen aplicándose. Una nueva ejecución de enable reemplaza el alcance específico de sesiones; no cambia el scope de memorias ni reglas. No se cambia una identidad por otra automáticamente.

### 4. Flujo automático y recuperación

- SessionStart ya descarga el Git privado; por lo tanto también actualiza los snapshots cifrados. No escribe transcripts en `~/.claude/projects/` ni abre conversaciones de manera automática.
- Stop (async) publica una copia cifrada si el transcript válido cambió desde el último snapshot. SessionEnd intenta una última copia, pero Claude impone un presupuesto de tiempo corto para este hook. Esperá a que Stop termine antes de cerrar; si la red o el lock impidieron sincronizar, reintentá manualmente.
- Se usa el mismo lock y pull/push del motor de memorias; no hay hooks de decisión adicionales ni cambios en los hooks de Quality Layer. No se fuerza el push.
- El nombre remoto es `sessions/<host>/<owner>/<repo>/<session-uuid>/<device-id>.jsonl.age`. El contenido es un encabezado JSON (repo, UUID, dispositivo, revisión Git) y el transcript crudo cifrados con age; nunca se escribe JSONL en claro al clon. Solo se exponen nombres de repositorio, IDs, tamaños e historial/fechas de Git.
- Se comprueba que la sesión pertenezca a la ruta nativa esperada del repo Git. Rutas no estándar, transcript incompleto, enlaces simbólicos o sesiones mayores a 16 MiB se omiten. Los archivos auxiliares de Claude, subagentes, checkpoints y datos de otros plugins quedan fuera.
- La misma sesión en dos dispositivos usa archivos distintos. No se mezcla ni reemplaza una historia divergente; para pasar a otra máquina se abre una nueva continuación. Cada equipo tiene un UUID aleatorio, generado una sola vez al habilitar.
- Cada snapshot modificado ocupa otro blob en el historial Git. El repositorio crecerá (una conversación larga repetida puede ocupar mucho espacio); no hay purga o rotación automática. Borrar una sesión local o deshabilitar el plugin no borra las copias remotas históricas.

#### Elegir una conversación

En cualquiera de los equipos, entrá al repositorio de trabajo. Esperá a que el equipo de origen haya publicado el turno más reciente. No hace falta abrir Claude ni ejecutar `sessions list` antes de recuperar la conversación.

```bash
memory-sync sessions resume --latest
```

La opción `--latest` usa el historial Git del clon privado actualizado. Busca el cambio más reciente de un archivo de sesión que siga existiendo para el remoto del proyecto actual. Considera todos los equipos, incluido el actual, y todas las ramas de ese proyecto. Un nuevo turno en una conversación existente puede convertirla en la última. La hora local, la fecha del archivo y el orden de los UUID no afectan la selección. El plugin crea un commit por copia. Si un commit externo modifica varias copias a la vez, se usa la primera ruta válida que devuelve Git.

| Necesidad | Comando |
| --- | --- |
| Retomar la última sesión de un equipo | `memory-sync sessions resume --latest --device ID_DEL_EQUIPO` |
| Ver las copias disponibles y sus dispositivos | `memory-sync sessions list` |
| Elegir una sesión concreta | `memory-sync sessions resume UUID` |
| Exigir el mismo commit del proyecto | `memory-sync sessions resume --latest --strict-revision` |
| Obtener solo la ruta de una copia descifrada | `memory-sync sessions restore --latest` |

Usá un UUID o `--latest` en cada recuperación. Para elegir una copia concreta de un UUID que existe en varios dispositivos, agregá `--device ID_DEL_EQUIPO`. Si no hay sesiones del proyecto o del dispositivo seleccionado, el comando termina con un error. Si falla la validación o el descifrado de la copia elegida, se detiene para evitar abrir por error otra conversación.

#### Qué ocurre si cambió el commit

Tanto `resume` como `restore` comparan el commit que se guardó con la sesión con el commit local del proyecto. Desde 1.2.1 las diferencias generan un aviso y la recuperación continúa. La opción anterior `--allow-revision-mismatch` sigue siendo válida y silencia el aviso. Es incompatible con `--strict-revision`. Las comprobaciones de autorización, proyecto, equipo, clave e integridad se mantienen en los tres modos.

`resume` descifra en una carpeta temporal privada, ejecuta `claude --resume /ruta/al/transcript.jsonl --fork-session` desde el proyecto y elimina la copia temporal cuando Claude termina. La continuación tiene un UUID nuevo. No sincroniza el código ni cambia el checkout. Revisá las rutas, los resultados de comandos anteriores y el estado de Quality Layer antes de seguir trabajando. Solo recuperá conversaciones de autores de confianza. Cifrar con age no acredita quién generó la copia.

`restore` deja una copia local descifrada con permisos 600. Los avisos van a la salida de error y la ruta sale por la salida estándar, que podés capturar para un lanzador compatible.

```bash
if FILE="$(memory-sync sessions restore --latest)"; then
  claude --resume "$FILE" --fork-session
  rm -- "$FILE"
  rmdir -- "$(dirname "$FILE")"
fi
```

Mantené las copias temporales fuera de Git. Un cierre abrupto puede dejar copias privadas bajo `~/.local/share/claude-memory-sync/session-imports/`.

### 5. Verificar o desactivar

En el proyecto original:

```bash
memory-sync sessions sync UUID-DE-LA-SESION
memory-sync sessions list
tail -n 40 "$HOME/.local/share/claude-memory-sync/sync.log"
```

El UUID de una sesión se puede identificar por los archivos `.jsonl` de la carpeta nativa del proyecto o por `sessions list` después de la sincronización. El comando sync permite publicar una sesión existente manualmente (una por vez). No hay una importación masiva del historial.

Verificá que el archivo Git tenga extensión `.jsonl.age` y que su primer renglón sea `age-encryption.org/v1`. La existencia de este encabezado no sustituye la prueba de descifrado. Los comandos manuales devuelven errores si falla el cifrado; los hooks solo registran errores sin emitir decisiones al agente. Al probar, usá una sesión sintética, sin material de trabajo sensible.

```bash
memory-sync sessions disable
```

Deshabilita solo las sesiones en el equipo actual. Los recuerdos/rules existentes siguen funcionando, y los snapshots cifrados anteriores permanecen en Git. Si hay una clave comprometida, no basta con cambiarla: hay que tratar el historial remoto como potencialmente expuesto.

### 6. Verificar el cambio de equipo

1. En un proyecto autorizado del primer equipo, pedile a Claude que recuerde un código de prueba solo en la conversación. Esperá a que termine el envío del turno.
2. Entrá en el mismo proyecto del segundo equipo y ejecutá `memory-sync sessions resume --latest`. Pedile el código sin repetirlo ni permitir que consulte archivos.
3. Agregá un segundo código en la continuación. Tras el envío, ejecutá el mismo comando en el primer equipo y pedí ambos códigos en orden.
4. Si las revisiones difieren, confirmá que ves un aviso y que Claude abre la conversación. Revisá `git status --short` y `git rev-parse HEAD` del proyecto antes y después. Podés probar `--strict-revision` por separado para comprobar el bloqueo opcional.

## Uso diario

Los hooks sincronizan las memorias de proyectos Git autorizados y las reglas globales autorizadas incluso fuera de Git. Para retomar una conversación, ejecutá `memory-sync sessions resume --latest` dentro del proyecto.

- SessionStart: sincroniza antes de comenzar a trabajar; si el índice cambió por una importación, lo entrega como referencia adicional porque el índice nativo puede haberse cargado antes del hook.
- Stop: sincroniza en segundo plano después de una respuesta.
- SessionEnd: intenta una última sincronización. Si otro hook ya está sincronizando, se evita una segunda operación concurrente.

Se utiliza un lock de sistema, no duplicación de commits cuando no hay cambios y no se usa force push. Git conserva commits pendientes si la red cae; se reintenta al próximo evento. Las operaciones Git tienen timeout; el hook no emite decisiones que bloqueen Claude. Si una sincronización es interrumpida, inspeccioná el clon dedicado antes de reanudarla.

El destino tiene esta estructura:

```text
projects/
└── github.com/
    └── openstackweb/
        ├── summit-api/
        │   └── memory/
        │       ├── MEMORY.md
        │       └── architecture.md
        └── openstackid/
            └── memory/
```

SSH y HTTPS se normalizan a una identidad común. Repositorios con igual nombre bajo distintos owners no se mezclan. Las ramas y clones del mismo remote comparten memoria; no se comparte el estado de archivos no pusheados. El scope de auto-memoria solo sincroniza archivos `.md` UTF-8 de la carpeta de memoria, incluso subcarpetas no ocultas; las sesiones tienen un mecanismo cifrado aparte.

## Importar memorias existentes / comandos manuales

El instalador **no hace una migración masiva automática**. El plugin va sincronizando cada proyecto cuando lo abrís. Para importar de una vez los repositorios autorizados:

```bash
CLI="$HOME/.local/share/claude-memory-sync/marketplace/plugins/memory-sync/scripts/cli.sh"
bash "$CLI" status
bash "$CLI" sync-all
```

Revisá antes los archivos a importar:
```bash
find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects" -type f -path '*/memory/*.md'
```

Forzar una sincronización puntual:
```bash
cd ~/git/summit-api
bash "$CLI" sync
```

El estado, ruta del clon y log se pueden consultar con `status`. Log local: `~/.local/share/claude-memory-sync/sync.log`. Si configuraste `CLAUDE_MEMORY_SYNC_HOME` de forma personalizada, adaptá estas rutas y asegurate de que la variable esté disponible en Claude.

Excluir un proyecto aunque esté dentro de la raíz autorizada:
```bash
bash "$CLI" exclude git@github.com:ORG/REPO.git
```
Reautorizarlo:
```bash
bash "$CLI" allow git@github.com:ORG/REPO.git
```

Excluir evita futuras sincronizaciones; **no elimina datos ya publicados ni su historial Git**.

## Conflictos y borrados

El motor compara hashes del último estado común, la copia local y el clon Git compartido, archivo por archivo.

- Si solo cambió el lado local, se exporta.
- Si solo cambió el remoto, se importa.
- Si ambos contienen el mismo resultado, se acepta.
- Si ambos cambiaron el mismo archivo a valores diferentes, no se sobreescribe ninguno y se guardan snapshots locales en `conflicts/`.
- Una primera importación con contenido diferente en ambos equipos también se considera conflicto.
- Un borrado se propaga únicamente cuando existe un estado común previo y el otro lado no cambió. Se preserva una copia local de lo eliminado o reemplazado.

Ver log y snapshots:
```bash
tail -n 40 ~/.local/share/claude-memory-sync/sync.log
find ~/.local/share/claude-memory-sync/conflicts -name conflict.json
```

Después de revisar las dos versiones, resolver un conflicto de un archivo concreto:
```bash
cd ~/git/summit-api
bash "$CLI" sync --file MEMORY.md --prefer local
# O elegir la versión del clon compartido:
bash "$CLI" sync --file MEMORY.md --prefer remote
```

También se puede editar manualmente ambas copias para que coincidan y luego sincronizar. Si Git reporta divergencia por commits simultáneos de los dos equipos, no se fuerza nada. Revisá el clon dedicado y resolvé el rebase/merge manualmente; los repos de trabajo no se tocan.

## Ubicación de memoria y compatibilidad con Claude Code

Por defecto Claude Code almacena memorias en `~/.claude/projects/<project>/memory/`. Para localizar la memoria se usan la raíz Git, la configuración de Claude y la ruta de la conversación recibida por el hook. Cuando autorizás las sesiones, el plugin también lee la conversación para cifrarla. El formato del nombre de carpeta no es una API estable; los casos ambiguos se omiten de forma segura. Worktrees con dos carpetas válidas, rutas largas, ubicaciones personalizadas o overrides detectados requieren revisión. Claude y QualityLayer podrían aplicar configuraciones administradas que no sean visibles en los archivos usuales: en ese caso verificá la ruta con `/memory` y deshabilitá este plugin si no corresponde.

Si necesitás sincronizar manualmente una ruta nativa específica:
```bash
bash "$CLI" sync --cwd ~/git/summit-api \
  --memory-dir /ruta/absoluta/al/proyecto/memory
```
La ruta explícita es solo para esa sincronización y debe terminar en `/memory`; no cambia la configuración de Claude. No uses este mecanismo para mezclar dos repositorios. No se sincronizan `CLAUDE.md`, `AGENTS.md`, `RTK.md`, hooks, settings, JSONL en claro, archivos de código, reglas no autorizadas ni memoria propia de QualityLayer.

## Seguridad y QualityLayer

- Sin escritura en el repositorio de código ni modificación manual de hooks de QualityLayer.
- No se instala ningún MCP ni se altera el flujo de planificación/revisión.
- La memoria importada puede influir en Claude, como su memoria nativa. El índice se etiqueta como referencia histórica y no como reglas.
- Para memorias y reglas, rechaza symlinks, archivos no regulares, no UTF-8, archivos excesivamente grandes y patrones comunes de credenciales. El filtro es conservador y **no es una solución DLP**; no detecta todos los secretos o datos de clientes. Revisá antes de sincronizar y autorizá solo repos apropiados.
- Los logs y las copias de conflictos permanecen en el equipo. Las sesiones autorizadas se envían cifradas. Las memorias y las reglas autorizadas se envían en texto plano.
- Solo se utilizan operaciones Git en el clon dedicado para publicar. No force push.
- Hooks independientes; la compatibilidad real depende de cómo QualityLayer lance Claude y de las políticas de plugins de tu instalación. No se certificó esa integración en máquinas reales.

## Pruebas

```bash
python3 -m unittest discover -s tests -v
```

Las pruebas usan repositorios Git temporales y dos clones. Cubren memorias, conflictos, reglas, permisos y sesiones, incluida la selección por historial Git cuando los relojes difieren. La mayoría de las pruebas de sesiones simulan age y el lanzamiento de Claude. Una prueba adicional usa age real si están instalados `age` y `age-keygen`. Para comprobar el funcionamiento en tus equipos, hacé también la prueba de cambio de equipo y verificá el flujo habitual de Quality Layer.

## Desinstalación

```bash
bash uninstall.sh
```

Deshabilita/elimina únicamente el plugin del scope user. Preserva los recuerdos nativos, el clon de memoria y sus backups. Si querés quitar también el marketplace local, podés usar `claude plugin marketplace remove local-memory-sync` (no elimina la historia de GitHub).

## Referencias oficiales

- https://code.claude.com/docs/en/cli-reference
- https://github.com/FiloSottile/age

- https://code.claude.com/docs/en/memory
- https://code.claude.com/docs/en/hooks
- https://code.claude.com/docs/en/plugins/manifest-reference
- https://code.claude.com/docs/en/plugins/install
- https://code.claude.com/docs/en/plugins/create-marketplace
