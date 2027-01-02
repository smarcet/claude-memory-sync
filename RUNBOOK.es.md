# Claude Memory Sync · Guía de operación

[English](RUNBOOK.md) · [README](README.md) · [Versión documentada](https://github.com/smarcet/claude-memory-sync/releases/tag/v1.3.7)

**Ubuntu y macOS · 1.3.7** · [Referencia de comandos](#referencia-de-comandos)

[Actualizar](#actualizar) · [Sesiones activas](#sincronizar-sesiones-activas) · [Proyectos sin `origin`](#proyectos-sin-origin) · [Diagnóstico](#diagnosticar-la-sincronización) · [Activar todas las reglas](#actualizar-y-activar-todas-las-reglas) · [Aprobar por lote](#aprobar-decisiones-de-todos-los-proyectos) · [Sincronizar todo](#sincronizar-todo) · [Reglas globales](#reglas-globales) · [Decisiones de revisión](#decisiones-de-revisión) · [Cambiar de equipo](#cambiar-de-equipo) · [Instalar](#instalar) · [Activar sesiones](#activar-sesiones) · [Verificar](#verificar) · [Resolver errores](#resolver-errores)

## Actualizar

Una vez por equipo, dejá terminar las transferencias, cerrá Claude y ejecutá este bloque desde la terminal si tenés el clon en `~/git/claude-memory-sync`. Si Git informa cambios locales incompatibles, revisalos antes de continuar.

```bash
cd "$HOME/git/claude-memory-sync" &&
git switch main &&
git pull --ff-only origin main &&
bash install.sh --upgrade &&
memory-sync version &&
claude plugin list &&
memory-sync doctor
```

Buscá `1.3.7` en la CLI y en la lista de plugins. [Revisá el diagnóstico local](#diagnosticar-la-sincronización) antes de reiniciar Claude. Se conservan permisos, claves y configuración. No hace falta repetir la instalación inicial ni volver a autorizar los proyectos.

Para instalar específicamente la versión 1.3.7, usá el [ZIP de la versión](https://github.com/smarcet/claude-memory-sync/releases/download/v1.3.7/claude-memory-sync-1.3.7.zip) en una carpeta nueva y ejecutá desde `bash install.sh --upgrade` en adelante.

**Antes de reiniciar Claude**, revisá el alcance en **cada** equipo. Si usaste `--authorize-all`, se pueden incluir repos anidados y proyectos cuyo único remoto tenga un nombre distinto de `origin`. Si los permisos de sesiones y aprendizaje abarcan todos los proyectos autorizados, también se aplican a esos repos.

```bash
memory-sync sync-all --dry-run
```

Revisá `projects[].checkout`, `skipped_details` y `errors`. Para dejar un proyecto afuera, entrá en su carpeta y ejecutá `memory-sync exclude "$(git remote get-url origin)"` en cada equipo. Reemplazá `origin` por el nombre del remoto activo o usá `memory-sync exclude local/tools` para un ID local. Esto [cancela sus envíos en cola](README.md#change-project-access).

Reiniciá Claude una vez para cargar la nueva versión. Para [sincronizar sesiones activas](#sincronizar-sesiones-activas) se usan los hooks y permisos existentes. Conservá la clave de age y la configuración de Quality Layer.

## Proyectos sin origin

**Una vez por equipo.** Partí de un repo Git existente bajo una raíz configurada. Si es la primera vez, [instalá el plugin](#instalar) antes de seguir. El clon privado de memorias sigue necesitando `origin`. Podés dejar los remotos de tu proyecto, Quality Layer y los hooks como están.

Desde el proyecto de trabajo, revisá los nombres de los remotos y el identificador que va a usar el plugin. Si `projects status` devuelve código `3`, revisá `reason` antes de seguir.

```bash
git remote
memory-sync projects status
```

| Qué muestra `git remote` | Qué hacer |
| --- | --- |
| `origin`, solo o con otros | Conservá la configuración actual. El plugin usa `origin` por defecto. |
| Un solo nombre distinto de `origin` | Revisá `project` y `authorized`. Si la URL de red es válida y el proyecto está autorizado, ya funciona. Si falta el permiso, usá `memory-sync allow "$(git remote get-url upstream)"` con el nombre de tu remoto. |
| Varios nombres, ninguno llamado `origin` | Elegí uno. Por ejemplo, ejecutá `memory-sync projects add "$HOME/git/app" --remote upstream`. |
| Ninguno | Registrá el repo con el bloque siguiente. Hasta que lo hagas, queda afuera incluso con `--authorize-all`. |

**Dos proyectos locales.** Reemplazá las rutas por las carpetas raíz de tus repos Git. El primer comando autoriza la memoria de los dos proyectos juntos. Si una ruta falla, no se guarda ninguno de los dos registros. Se respetan las exclusiones. Registrar un repo no sube datos ni cambia los permisos de sesiones y aprendizaje. Si ya habilitaste alguna de esas funciones para todos los proyectos autorizados, puede entrar en acción en el próximo hook o sincronización.

```bash
memory-sync projects add "$HOME/git/tools" "$HOME/git/personal/scanner" &&
memory-sync projects list &&
memory-sync sync-all --dry-run
```

Buscá `local/tools` y `local/scanner` en `projects[].project`. Para los ID locales, `projects[].remote` vale `null`. Revisá `skipped_details` y `errors`. Si el alcance es el esperado, ejecutá `memory-sync sync-all`. Se mantienen las [verificaciones de Quality Layer](#verificar).

**Mismo proyecto, otra carpeta en la Mac.** Primero tené el proyecto de trabajo disponible en destino. Si la carpeta del segundo repo se llama `work-scanner` en la Mac, usá el nombre `scanner` para vincularlo al mismo proyecto.

```bash
memory-sync projects add "$HOME/git/work-scanner" --local scanner &&
memory-sync projects status "$HOME/git/work-scanner"
```

En ambos equipos buscá `local/scanner` en `project`, `null` en `remote` y `true` en `authorized`. Sincronizá primero en origen y después en destino. Las notas se guardan en `projects/local/scanner/memory/` y las sesiones autorizadas y cifradas en `sessions/local/scanner/`. El código fuente queda en cada equipo.

Elegí nombres distintos para proyectos distintos. Por defecto se usa el nombre de la carpeta. Si hace falta, indicá otro con `--local` para un solo proyecto. Usá de 1 a 64 caracteres, empezando con una letra o un número. Se admiten letras ASCII minúsculas, dígitos, guion y guion bajo. Cada nombre puede tener una sola carpeta principal por equipo. Sus worktrees comparten el registro.

**Pausar o modificar un registro.** Usá `memory-sync exclude local/tools` en cada equipo para excluir ese ID y `memory-sync allow local/tools` para volver a autorizarlo.

**Si un proyecto registrado deja de sincronizarse**, compará `memory-sync projects list` con `memory-sync projects status RUTA`. Revisá si alguien reemplazó `.git`, agregó un remoto a un repo local, agregó `origin` junto al remoto elegido o cambió la identidad de ese remoto.

Antes de usar `memory-sync projects remove RUTA` para quitar la asociación, completá los envíos pendientes. Quitar un ID local cancela sus envíos en cola y puede bloquear un push con [commits sin publicar](README.md#security-and-troubleshooting) de ese proyecto. La detección automática puede volver a activarse. Los datos publicados siguen bajo el ID anterior. La migración es manual.

## Uso diario

Con la 1.3.7 instalada, dejá Claude abierto. En otra terminal, ejecutá este comando desde cualquier carpeta de Ubuntu o macOS.

```bash
memory-sync sync-all
```

**Al cambiar de equipo**, [verificá que se haya enviado la última respuesta](#cambiar-de-equipo) antes de repetir el comando en destino. Para continuar, entrá en el proyecto de destino y ejecutá `memory-sync sessions resume --latest`.

Si habilitaste sesiones, `sync-all` también puede subir conversaciones antiguas cifradas. Para sincronizar solo las memorias de los proyectos, usá `memory-sync sync-all --memory-only`.

**Cómo saber si terminó.** Buscá `"ok": true` y `"dry_run": false`. Aunque la ejecución haya salido bien, pueden quedar [sesiones activas](#sincronizar-sesiones-activas) en cola. Para confirmar el envío completo, verificá que `sessions_pending`, `sessions_deferred`, `sessions_unchecked` y `queued` en `summary` estén en cero. Si `learning_pending` es mayor que cero, [revisá los pendientes](#aprobar-decisiones-de-todos-los-proyectos). [Ver el detalle](#comprobar-el-resultado).

## Sincronizar sesiones activas

Podés seguir trabajando en Claude. Para sincronizar **un solo proyecto**, abrí otra terminal en la carpeta de ese repo con el mismo perfil de Claude. Si [habilitaste las sesiones](#activar-sesiones) y podés compartir todas las conversaciones pendientes del proyecto, ejecutá estos comandos.

```bash
memory-sync sessions sync-all
memory-sync sessions status
```

Para enviar una sola conversación, reemplazá `UUID` por su ID en `memory-sync sessions sync UUID`. Si recibís `changed: true` y `deferred: true` juntos, la copia remota se actualizó y quedan datos por enviar. Para todos los proyectos autorizados, usá [el comando diario](#uso-diario).

- Si el archivo cambia durante la comprobación, el plugin hace hasta tres intentos de lectura local. Cifra los registros JSONL completos y validados hasta el último salto de línea. Si todavía se está escribiendo el primer registro, aún no hay nada para subir.
- Si queda una línea a medio escribir o Claude agrega datos durante el envío, el plugin programa otra pasada en segundo plano. Por ejemplo, `deferred: 1` y `failed: 0` indican que hay una copia verificada y quedan datos por enviar de una sesión. Buscá el UUID en `deferred_sessions`. Esa misma conversación puede figurar como `pending: 1` y `queued: 1`.
- Dejá que el proceso se ponga al día. Después de la respuesta, ejecutá `memory-sync sessions status`. Para confirmar que se envió todo el proyecto, buscá `authorized: true`, ningún error y `pending`, `unknown` y `queued` en cero. Si hay una transferencia en curso, volvé a consultar cuando termine. [Revisá los errores](#resolver-errores) sin borrar archivos ni vaciar la cola.

### Cuándo se envían los cambios

| Tamaño del archivo | Cuándo se intenta la subida automática |
| --- | --- |
| Hasta 16 MiB | Al terminar cada respuesta. |
| Más de 16 y hasta 512 MiB | Dos minutos después de la última respuesta o cuatro minutos después de la primera pendiente, lo que ocurra antes. Al cerrar la sesión se solicita el envío inmediato. |
| Más de 512 MiB | Supera el límite. Conservá el archivo y empezá otra conversación para el trabajo nuevo. |

Mantené el equipo despierto. Ante fallos temporales, la cola reintenta a los 15 segundos y duplica la espera hasta un máximo de 15 minutos. Después de reiniciar el equipo, el próximo hook puede reactivar la cola. El plugin usa los hooks y la cola sin vigilar el archivo en forma permanente.

## Aprobar decisiones de todos los proyectos

Usá el equipo y el perfil de Claude donde capturaste las decisiones. Si ya tenés pendientes, empezá en el paso 2 desde cualquier carpeta. Se incluyen los proyectos autorizados con la captura activa. Si hay varios clones del mismo remoto, el historial se revisa una sola vez.

**1. Recuperar decisiones anteriores (opcional).** Dentro de un proyecto autorizado, ejecutá `memory-sync learning backfill --all --dry-run`. Revisá `added` y `failed`. Si querés guardar los resultados para revisarlos, ejecutá `memory-sync learning backfill --all`. Este paso lee conversaciones locales y deja las propuestas en tu equipo.

**2. Revisar sin publicar.** El listado incluye el texto de cada decisión y la ruta del proyecto. Mantenelo privado. La vista previa usa la copia local del repo privado y funciona sin conexión.

```bash
memory-sync learning list --all
memory-sync learning approve-all --all --dry-run
```

Revisá `eligible` y `held` en `summary`. Las preferencias, las decisiones contradictorias sobre un tema y los archivos editados a mano requieren revisión individual. Una regla global necesita permiso para su archivo y puede afectar a todos los proyectos. Esta aprobación manual también cubre las decisiones globales explícitas si desactivaste la captura global automática.

**3. Aprobar y publicar.** Si estás de acuerdo con todas las decisiones elegibles, ejecutá el bloque siguiente. El comando vuelve a evaluar el lote. Los nuevos pendientes y los cambios del remoto pueden modificar el resultado. Las decisiones aceptadas se publican en **Markdown en texto plano** aunque uses cifrado para las sesiones.

```bash
memory-sync learning approve-all --all
```

En `summary`, verificá `approved`, `held` y `errors`. Volvé a usar `memory-sync learning list --all` para ver qué queda. Podés [resolver un caso puntual](#recuperar-decisiones-anteriores) sin cambiar de carpeta con `memory-sync learning approve ID --cwd "/ruta/del/proyecto"`. Reemplazá el ID y la ruta por los del listado.

## Si learning list devuelve una lista vacía

Con `memory-sync learning list --all`, `[]` significa que no hay decisiones pendientes ni listas para procesar en los proyectos incluidos de este equipo. Sin `--all` solo consultás el proyecto actual. Desde el clon del plugin verías los datos del propio plugin. Para investigar un caso, entrá en la carpeta del proyecto de trabajo.

```bash
memory-sync learning status
memory-sync learning history
```

- Verificá que `project` sea el repo esperado. `all_authorized_projects` indica el alcance del permiso. Los contadores corresponden al proyecto actual.
- Si `enabled` es `false`, elegí [cómo activar la captura](#activar-la-captura). Si es `true`, los mensajes nuevos se procesan desde la activación.
- Para buscar decisiones anteriores en todos los proyectos, seguí el [paso 1 de la revisión por lote](#aprobar-decisiones-de-todos-los-proyectos).

## Sincronizar todo

**Si venís de la 1.3.0 o anterior, revisá los permisos antes del primer envío.** Si ya habilitaste las sesiones, `sync-all` puede subir conversaciones viejas que nunca volviste a abrir. Para mantener el alcance anterior, usá `memory-sync sync-all --memory-only` también en tus scripts.

1. [Actualizá](#actualizar) ambos equipos. Usá el perfil de Claude habitual en cada equipo, incluido `CLAUDE_CONFIG_DIR` si lo configuraste.
2. Revisá los permisos y el inventario desde cualquier carpeta del equipo de origen.

```bash
memory-sync version
memory-sync status
memory-sync rules status
memory-sync sync-all --dry-run
```

La vista previa guarda un resumen local, muestra cantidades locales y compara sesiones autorizadas con el remoto. Para compararlas puede descargar objetos Git y actualizar la caché. No sube archivos ni modifica la cola. Tampoco simula la combinación de Markdown ni procesa decisiones nuevas. Para revisar los UUID de un proyecto, entrá en su carpeta y ejecutá `memory-sync sessions sync-all --dry-run`.

Si el alcance es correcto, ejecutá este comando en origen. Cuando termine, revisá el alcance en destino y repetí el comando allí. **Los dos equipos pueden subir cambios.**

```bash
memory-sync sync-all
```

- Intercambia notas de los proyectos detectados y permitidos bajo las raíces configuradas. Omite el repo privado de destino y los proyectos excluidos.
- Sincroniza las reglas autorizadas existentes en una sola pasada, incluso sin proyectos detectados. Ya no tenés que agregar `rules sync`. Reiniciá Claude para cargar las reglas que recibiste.
- Con el aprendizaje activo, procesa los turnos que falten desde la activación. Las decisiones aceptadas viajan con las notas o reglas. Las pendientes siguen en tu equipo. Para recuperar decisiones anteriores, usá el [backfill](#recuperar-decisiones-anteriores).
- Cifra y sube sesiones locales nuevas o ampliadas de hasta 512 MiB en los proyectos autorizados. Reintenta la cola de este dispositivo y perfil, y retira solo los trabajos confirmados. Para retomar una conversación, seguí los pasos de [cambio de equipo](#cambiar-de-equipo).

### Comprobar el resultado

El comando devuelve un único objeto JSON. Mantenelo en privado porque incluye rutas locales. Revisá `ok`, `dry_run`, `memory_only` y el resumen `summary`.

| Campos de `summary` | Qué revisar |
| --- | --- |
| `projects`, `unique_projects`, `skipped` | Carpetas incluidas, proyectos distintos y carpetas omitidas. Buscá la ruta y el motivo en `skipped_details`. |
| `sessions_local`, `sessions_shared` | Sesiones locales y referencias adicionales en otros worktrees. Para el total de sesiones usá solo el primer número. |
| `sessions_ambiguous` | IDs de sesión con archivos distintos en el mismo proyecto. Esas sesiones quedan sin enviar. |
| `memory_changes`, `rule_changes` | Cuentan cambios en ambos sentidos. Cero puede indicar que ambas copias ya coinciden. |
| `sessions_uploaded`, `sessions_pending`, `queued` | Para confirmar un envío completo buscá cero pendientes y cero en cola. Una misma sesión puede figurar en ambas cantidades. |
| `sessions_deferred` | Sesiones con una copia verificada y datos más recientes en cola. Pueden figurar también en `sessions_pending`. |
| `sessions_unchecked` | Proyectos con permiso de sesiones cuya comparación quedó incompleta. Revisá `errors` antes de confiar en el conteo de pendientes. |
| `learning_pending` | Revisá los pendientes con `memory-sync learning list --all`. Repetir la sincronización no los aprueba. |
| `conflicts`, `errors` | Buscá el detalle en `global`, `projects` y `errors`. |

En la vista previa fijate en `global.local` y en los campos `memory.local` y `sessions.local` de cada proyecto cuando estén disponibles. Si falla un paso, un cero puede indicar que faltó verificar datos.

El código de salida `0` indica que terminó la operación solicitada. Una vista previa exitosa no confirma una subida. El código `3` avisa que quedaron errores, conflictos o trabajo incompleto. Es posible que otros cambios ya hayan llegado a GitHub. El código `1` puede indicar un problema de configuración. [Corregí la causa](#resolver-errores) y repetí el comando.

## Diagnosticar la sincronización

**¿La última ejecución subió algo?** En el equipo de origen, usá el mismo perfil de Claude. Ejecutá estos comandos desde cualquier carpeta.

```bash
memory-sync doctor
memory-sync doctor --json --history 5
```

1. `doctor` revisa este equipo sin conectarse a GitHub. Comprobá la configuración, el clon privado, la clave y herramientas de sesiones, la cola y las reglas protegidas. Conserva tus archivos y hooks. El código `3` indica que falló una comprobación actual. Si solo hay advertencias, devuelve `0`. [Probá Quality Layer](#verificar) aparte con una revisión real.
2. En el JSON, `last_sync` muestra la última ejecución registrada de `sync-all` sin `--dry-run`. Si figura `null`, no queda ninguna en el historial. Revisá `ok`, `memory_only`, `summary.sessions_uploaded` y `errors`. La vista previa siempre muestra cero subidas. Una ejecución real también puede mostrar cero si los archivos ya coinciden.
3. Para revisar una carpeta, buscá su ruta en `projects[].checkout` y anotá el valor de `ref` de esa fila. Buscá el mismo `ref` en `last_sync.projects` y mirá `sessions.uploaded` y `sessions.deferred`. El historial refleja el final de esa ejecución. Para comparar las sesiones autorizadas con el remoto ahora, usá `memory-sync sync-all --dry-run`.

`--history N` admite de 1 a 50 y por defecto muestra una ejecución. La carpeta local `history/` conserva las últimas 50 ejecuciones de `sync-all` por perfil de Claude, incluidas las vistas previas. Los registros incluyen fecha y hora UTC, cantidades, opciones, identificadores de carpeta calculados con un hash y categorías de error. Mantené el JSON en privado porque el inventario actual incluye nombres de proyectos y rutas.

Cuando hay errores, `memory-sync doctor --history 5` muestra la ruta si puede identificarla entre las carpetas actuales. También funciona con los registros de 1.3.5. Si la carpeta desapareció o cambió de nombre, muestra la referencia guardada. El historial en disco conserva solo la referencia. Evitá compartir las rutas. Para ver el estado actual, ejecutá `memory-sync sessions status` en cada carpeta afectada.

En el JSON, si hay una referencia local de la rama remota, `clone.ahead` y `clone.behind` comparan el clon privado con la última referencia descargada. GitHub puede haber cambiado desde entonces.

**Falta un repo.** Con `memory-sync status` revisá las carpetas raíz y los permisos. La búsqueda sigue dentro de otros repositorios. Por ejemplo, `~/git/team/api` puede aparecer aunque `~/git/team` tenga su propio `.git`. Se omiten enlaces simbólicos, carpetas ocultas, `vendor`, `node_modules` y el clon privado. Revisá `missing_roots` y `skipped` en `doctor --json`, o `skipped_details` y `errors` en la vista previa. En la carpeta del proyecto, verificá la identidad del proyecto y los worktrees.

```bash
git remote
memory-sync projects status
git worktree list
memory-sync sessions status
```

**El proyecto figura dos veces.** Revisá `checkout` en ambas filas. Si `app` y `app-fix` comparten tres archivos de sesión, el lote muestra dos carpetas, un proyecto, `sessions_local: 3` y `sessions_shared: 3`. Son tres conversaciones. Cada archivo cuenta una vez en `sessions.local` de una carpeta y la referencia adicional figura en `sessions.shared` de la otra. Si hay un cuarto archivo exclusivo de `app-fix`, también se procesa. Evitá sumar los dos resultados individuales de `sessions status`. Los proyectos con nombres parecidos y distintos identificadores siguen separados.

## Actualizar y activar todas las reglas

**Una vez en Ubuntu y después en la Mac.** Si ya instalaste el plugin y lo clonaste en `~/git/claude-memory-sync`, dejá terminar las transferencias y cerrá Claude en ambos equipos. El último comando sincroniza las reglas de inmediato en ambos sentidos. Solo usalo si podés compartirlas en texto plano y confiás en todos los que escriben en el repo privado.

Para revisar primero o dejar archivos afuera, [actualizá sin activar](#actualizar) y seguí los pasos de [reglas globales](#reglas-globales).

```bash
cd "$HOME/git/claude-memory-sync" &&
git switch main &&
git pull --ff-only origin main &&
bash install.sh --upgrade &&
memory-sync version &&
memory-sync rules allow-all
```

Buscá `1.3.7`, `"allow_all": true` y `"conflicts": []`. Revisá `protected` para ver qué reglas de Quality Layer se preservaron y `skipped` para ver otras omisiones. [Confirmá qué llegó a GitHub](#ver-lo-que-llegó-a-github). Si también había reglas propias en la Mac, ejecutá `memory-sync rules sync` en Ubuntu para recibirlas ahora. Reiniciá Claude.

**Si ya tenés la 1.3.3 o una posterior**, alcanza con `memory-sync rules allow-all` en cada equipo y perfil de Claude. Las reglas nuevas se detectan en la próxima sincronización sin tener que autorizarlas una por una.

## Reglas globales

**Para activar todo una vez por equipo y perfil de Claude**, usá `memory-sync rules allow-all`. El comando guarda el permiso y sincroniza de inmediato en ambos sentidos. Si ya lo activaste, `memory-sync rules sync` sincroniza solo reglas y `memory-sync sync-all` ya las incluye.

### Revisar antes de activar

Ejecutá la vista previa en ambos equipos. Funciona sin conexión y no cambia permisos ni archivos.

```bash
memory-sync rules allow-all --dry-run
```

Revisá `~/.claude/rules/` o `$CLAUDE_CONFIG_DIR/rules/` y las reglas de `global/rules/` en el repo privado. Se comparten en texto plano. Cualquier persona con permiso de escritura en ese repo puede cambiar las instrucciones de Claude en todos tus proyectos.

| Campo | Cómo interpretarlo |
| --- | --- |
| `allow_all` | Con `"dry_run": true` muestra la propuesta. Para ver el permiso guardado usá `memory-sync rules status`. |
| `matched_local` | Archivos locales que cumplen los criterios. |
| `matched_remote` | La vista previa usa el clon en caché. Puede haber cambios más recientes en GitHub. |
| `protected` | Reglas de Quality Layer o Pilot que se dejan intactas. |
| `skipped` | Rutas omitidas en ambos sentidos y el motivo. Revisá los dos equipos si falta una regla. |
| `excluded` | Exclusiones manuales. Se aplican en ambos sentidos. |
| `allowed` y `patterns` | Permisos previos por nombre y por patrón. No hace falta que `allowed` enumere todos los archivos. |

**Quality Layer.** El plugin protege [18 nombres reservados y las rutas registradas en los manifiestos](README.md#what-gets-protected) aunque haya permisos anteriores. Si un archivo administrado no figura en `protected`, excluilo en ambos equipos antes de habilitar la sincronización. Por ejemplo, `memory-sync rules exclude private.md "team/Local notes.md"`. Usá las rutas reales relativas a la carpeta de reglas. Las exclusiones se mantienen al cambiar de perfil dentro de la misma configuración del plugin.

**Alcance.** Se incluyen los archivos `.md` actuales y futuros, también los de subcarpetas y los nombres con espacios o tildes. Se omiten rutas ocultas y enlaces simbólicos. Los límites son 256 KiB por archivo, 1.000 reglas y 20 MiB por lado. Las verificaciones de credenciales no detectan todos los secretos. Las rutas absolutas del texto se copian tal cual.

### Activar o cambiar los permisos

Con la versión actualizada, ejecutá esto primero en origen y después en destino desde cualquier carpeta.

```bash
memory-sync rules allow-all
```

Comprobá `"conflicts": []`. `changes` cuenta cambios en ambos sentidos y puede ser cero si las copias coinciden. Si falla la red, el permiso queda guardado. Cuando vuelva la conexión, reintentá con `memory-sync rules sync`. Reiniciá Claude para cargar las reglas recibidas.

Los próximos cambios se sincronizan al completarse un hook de sincronización (`SessionStart`, `Stop` o `SessionEnd`) o al ejecutar una sincronización manual. Con Claude cerrado, crear una regla no dispara una subida.

| Quiero | Comando |
| --- | --- |
| Consultar permisos sin conectarme | `memory-sync rules status` |
| Volver a incluir una regla propia con `allow-all` activo | `memory-sync rules allow "team/Local notes.md"` |
| Desactivar el permiso amplio y conservar permisos individuales, patrones y exclusiones | `memory-sync rules disable-all` |
| Autorizar un nombre puntual | `memory-sync rules allow review-checklist.md` |
| Detectar nuevos nombres locales con prefijo `fn-` | `memory-sync rules allow-pattern 'fn-*.md'` |
| Detectar nuevos nombres `fn-` locales y remotos | `memory-sync rules allow-pattern 'fn-*.md' --include-remote` |
| Quitar el patrón FN | `memory-sync rules exclude-pattern 'fn-*.md'` |

Para limitar el alcance, desactivá primero `allow-all` y revisá los permisos que quedaron en `rules status`. Si antes usaste `rules allow *.md`, los nombres autorizados por ese comando siguen registrados. Excluí cada archivo que quieras dejar afuera. Las rutas de subcarpetas dependen de `allow-all` aunque hayas quitado una exclusión con `rules allow`. Las exclusiones conservan el archivo y el historial Git. El patrón FN solo detecta archivos en la raíz de la carpeta de reglas. Para compartirlos en ambos sentidos, habilitá la opción con `--include-remote` en los dos equipos.

### Ver lo que llegó a GitHub

Desde cualquiera de los equipos, con la rama privada predeterminada `main`, este bloque actualiza la referencia remota sin cambiar el directorio de trabajo ni el `FETCH_HEAD` que usa el plugin. Si tu rama es otra, reemplazá `main` en ambos bloques.

```bash
R="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}/repo"
git -C "$R" fetch --no-write-fetch-head origin refs/heads/main:refs/remotes/origin/main &&
git -C "$R" ls-tree -r --name-only origin/main -- global/rules/
```

Para comparar el **contenido** de una regla con la versión remota recién consultada, cambiá el nombre de ejemplo. Los dos identificadores Git deben coincidir.

```bash
R="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}/repo"
name=fn-example.md
git -C "$R" hash-object --no-filters "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/rules/$name" &&
git -C "$R" rev-parse --verify "origin/main:global/rules/$name"
```

## Decisiones de revisión

**Elegí qué puede salir de tu equipo.** El plugin lee tus mensajes locales de Claude Code. Las decisiones aceptadas se guardan en Markdown **en texto plano** en el repo privado, incluso si desactivaste el envío de sesiones cifradas. Las reglas globales pueden afectar a todos los proyectos. Autorizá solo archivos propios y revisá el contenido antes de compartir información sensible.

### Activar la captura

Primero [actualizá el plugin](#actualizar) en cada equipo. Dentro del proyecto de trabajo donde usás Claude, elegí **un** comando. Repetilo en el otro equipo si también querés capturar decisiones ahí.

| Modo | Comando |
| --- | --- |
| Revisar todo antes de guardar en este proyecto | `memory-sync learning enable --review-only` |
| Guardar automáticamente decisiones claras del proyecto y revisar las globales | `memory-sync learning enable` |
| Guardar automáticamente decisiones claras de proyecto y globales en todos los proyectos autorizados | `memory-sync learning enable --authorize-all --auto-global` |

```bash
memory-sync projects status
memory-sync learning status
memory-sync rules status
```

Usar `--authorize-all` reemplaza la configuración de captura por proyecto e incluye proyectos futuros que cumplan los requisitos. Aplicá después las excepciones por proyecto. Protegé los pendientes y el historial local.

Para archivos globales, verificá los [permisos de reglas](#reglas-globales) en ambos equipos. Con `"allow_all": true` o `"fn-*.md": "both"`, los nuevos `fn-learned-<tema>.md` ya están incluidos salvo exclusiones y protecciones. Si tenías una regla propia que le pedía a Claude anotar decisiones, revisala para evitar duplicados.

### Guardar una decisión

Mandá uno de estos ejemplos como **mensaje tuyo en Claude Code**, en una sola línea. Mantené el mismo tema si cambia la decisión.

```text
Decision [project:pagination]: Use cursors | Why: Stable ordering | Ref: PR #42
Decisión [global:reviews]: Escribir los comentarios en inglés | Motivo: Consistencia | Ref: PR #42
```

El primero va a `review-pagination.md` en la memoria del proyecto, con un enlace desde `MEMORY.md`. El segundo va a `~/.claude/rules/fn-learned-reviews.md` tras la aprobación o la captura automática autorizada. Para habilitar solo ese nombre, usá `memory-sync rules allow fn-learned-reviews.md` en ambos equipos. Reiniciá Claude para recargar las reglas.

Esperá a que termine el turno. Los hooks existentes `Stop` y `SessionEnd` inician el procesamiento en segundo plano. Consultá `memory-sync learning list` y `memory-sync learning history` en origen. Verificá el proyecto en destino con `memory-sync sync` y las [reglas globales en GitHub](#ver-lo-que-llegó-a-github). Para reintentar manualmente, ejecutá `memory-sync learning sync` en el proyecto de origen. También sincroniza las demás notas y reglas autorizadas. Que figure `accepted` en el historial local no confirma que llegó a GitHub.

### Recuperar decisiones anteriores

Una vez activada la captura, hacé la prueba en el equipo que conserva las conversaciones locales. El comando lee el historial del proyecto actual, incluidos los turnos anteriores a la activación. Las copias cifradas en GitHub por sí solas no alcanzan.

```bash
memory-sync learning backfill --dry-run
```

Para una sola conversación, agregá `--session UUID` con su identificador real. Para varios proyectos, seguí la [guía de aprobación por lote](#aprobar-decisiones-de-todos-los-proyectos). Si solo querés revisar este proyecto y el resultado de la vista previa es correcto, ejecutá estos comandos.

```bash
memory-sync learning backfill
memory-sync learning list
```

**El backfill requiere aprobación incluso en modo automático.** Revisá el texto, el alcance y las reglas vigentes. Para aprobar las decisiones elegibles de un solo proyecto, usá `memory-sync learning approve-all --dry-run` y, tras verificar el resultado, `memory-sync learning approve-all`. Para resolver un caso individual, revisá `hold` y `replaces`. Elegí una acción y usá los identificadores reales.

| Acción | Comando |
| --- | --- |
| Guardar y compartir | `memory-sync learning approve ID` |
| Reemplazar una decisión distinta sobre el mismo tema | `memory-sync learning approve ID --replace OLD_ID` |
| Descartar | `memory-sync learning reject ID` |

Para detener futuras capturas, ejecutá `memory-sync learning disable` en cada equipo. La sincronización normal de memorias y reglas sigue activa. Se conservan los archivos y el historial Git. Para corregir una decisión, escribí la nueva con el mismo tema y revisá ambas versiones.

## Cambiar de equipo

Para poner al día todos los proyectos, seguí [Sincronizar todo](#sincronizar-todo). Los pasos siguientes sirven para transferir la sesión de un solo proyecto sin procesar todo el historial.

**Origen.** [Habilitá las sesiones en ambos equipos](#activar-sesiones) si todavía no lo hiciste. Esperá a que termine la última respuesta que querés llevarte. Podés dejar Claude abierto. Desde el proyecto de trabajo, verificá el ID del proyecto y procesá lo que quede en cola.

```bash
memory-sync projects status
memory-sync sync
memory-sync sessions flush
memory-sync sessions status
```

Verificá el proyecto, `authorized: true`, `failed: 0` en la cola y la ausencia de errores. Para dejar todo al día buscá `pending: 0`, `unknown: 0` y `queued: 0`. Si hay conversaciones antiguas que preferís dejar locales, verificá que el UUID que necesitás no figure en `pending_sessions`, `unknown_sessions` ni `queue`. Un valor `null` indica que no se pudo verificar.

**Destino.** Abrí el mismo proyecto en el otro equipo. Verificá que coincida el ID en `project`. Pueden variar el nombre del remoto y el uso de SSH o HTTPS. Los proyectos locales necesitan [el mismo nombre registrado](#proyectos-sin-origin).

```bash
memory-sync projects status
memory-sync sessions status
memory-sync sessions resume --latest
```

Puede haber cero sesiones locales y varias remotas. `--latest` sigue el orden de publicación de ese proyecto en Git, incluyendo todos los dispositivos y ramas. Abre una continuación con otro UUID y conserva la conversación original. Si el commit difiere, avisa y continúa sin cambiar tu checkout. Para exigir coincidencia agregá `--strict-revision`. Usá `memory-sync sessions list` y `memory-sync sessions resume UUID --device DEVICE_ID` para elegir otra copia.

### Subir conversaciones anteriores

En el proyecto de origen, ejecutá `memory-sync sessions sync-all --dry-run`. Revisá el proyecto, los UUID y los tamaños antes de publicar. Si querés subir todas las pendientes de **ese proyecto**, ejecutá lo siguiente.

```bash
memory-sync sessions sync-all
memory-sync sessions status
```

Para una sola, usá `memory-sync sessions sync UUID`. `new` y `updated` suman `pending` para este dispositivo. `synced` compara el contenido y `remote` cuenta UUID únicos entre dispositivos. Igual cantidad local y remota no garantiza que coincida el último turno. `flush` procesa trabajos ya encolados para esta copia del proyecto y configuración de Claude. Puede quedar historial sin encolar.

## Instalar

Solo para equipos nuevos. Repetí la instalación en cada uno.

1. Creá una sola vez en GitHub un repositorio **privado**, inicializado con README. Verificá su visibilidad y tu acceso de escritura. Usá el mismo destino privado en ambos equipos.
2. Tené Git, Bash, Python 3.9 o superior y Claude Code con soporte para plugins. Ubicá el repo Git de trabajo en cada máquina bajo la raíz autorizada. Antes de instalar, anotá los plugins y hooks que ya tenés con `claude plugin list` y `/hooks`. Comprobá el acceso SSH con `ssh -T git@github.com`. El saludo con tu usuario confirma la autenticación aunque GitHub devuelva código 1.
3. Reemplazá las dos rutas de ejemplo. La primera es el remoto de datos y la segunda, el directorio de tu proyecto existente. Este bloque comprueba que la rama privada esté inicializada y autoriza un proyecto.

Este ejemplo usa `origin` en el repo de trabajo. Si tu remoto tiene otro nombre, usalo en la línea `PROJECT=`. Si el proyecto no tiene remotos, reemplazá esa línea completa por `PROJECT=local/tools &&` con el nombre elegido. Después de instalar, [registrá la ruta](#proyectos-sin-origin).

```bash
STORE=git@github.com:YOUR_USER/private-memory.git
WORK="$HOME/git/team/api"
mkdir -p "$HOME/git" &&
git ls-remote --exit-code "$STORE" HEAD &&
PROJECT="$(git -C "$WORK" remote get-url origin)" &&
git clone https://github.com/smarcet/claude-memory-sync.git "$HOME/git/claude-memory-sync" &&
cd "$HOME/git/claude-memory-sync" &&
bash install.sh --remote "$STORE" --root "$HOME/git" --allow "$PROJECT" --confirm-private
```

Si ya tenés el código del plugin en esa ruta, omití la línea `git clone`. Para incluir todos los repos elegibles actuales y futuros de la raíz, podés reemplazar `--allow "$PROJECT"` por `--authorize-all`. Ese permiso cubre solo las notas. Si aparece `gh unavailable`, el instalador depende de tu confirmación de privacidad.

```bash
export PATH="$HOME/.local/bin:$PATH"
memory-sync version
memory-sync status
claude plugin list
```

Revisá el destino, la rama y las raíces. La instalación por sí sola no sube archivos. [Verificá la identidad del proyecto](#proyectos-sin-origin) antes de reiniciar Claude. Dentro de la carpeta de trabajo revisá `memory-sync projects status` y ejecutá `memory-sync sync` para la primera sincronización. Para agregar otro repo con `origin` ejecutá `memory-sync allow "$(git remote get-url origin)"` desde su carpeta.

**Si ya instalaste el plugin y querés autorizar todas las notas bajo una raíz**, revisá `memory-sync status` y el remoto privado antes de usar `memory-sync init --remote "$STORE" --root "$HOME/git" --authorize-all --confirm-private` con la variable `STORE` del bloque anterior. Incluye también las demás raíces configuradas. Repetir `init` con un alcance menor no revoca ese permiso. Usá exclusiones por proyecto.

## Activar sesiones

Es opcional. Si `memory-sync sessions status` ya muestra `enabled: true`, conservá la identidad actual. Para agregar un proyecto de trabajo elegible, ejecutá `memory-sync sessions allow` dentro de ese repo en cada equipo. Las conversaciones pueden contener código, secretos y datos de terceros. Autorizá únicamente los proyectos que puedas compartir.

**Primera configuración.** Instalá `age` en ambos equipos con `sudo apt update && sudo apt install age` en Ubuntu o `brew install age` en macOS. Verificá `age --version` y `command -v age-keygen`. Solo si todavía no tenés una identidad, generala **una vez en origen**.

```bash
(
  set -e
  umask 077
  D="$HOME/.config/claude-memory-sync"
  mkdir -p "$D"
  chmod 700 "$D"
  if [ ! -e "$D/session.agekey" ] && [ ! -L "$D/session.agekey" ]; then
    age-keygen -o "$D/session.agekey"
  fi
)
```

Guardá una copia de seguridad segura. Transferí la misma clave privada por un canal confiable, fuera de Git y del chat. Si usás SSH, primero verificá la identidad del equipo de origen. En **destino**, reemplazá el usuario y el host. Si el archivo ya existe, comprobá la clave pública antes de hacer nada.

```bash
(
  set -e
  umask 077
  D="$HOME/.config/claude-memory-sync"
  mkdir -p "$D"
  chmod 700 "$D"
  if [ ! -e "$D/session.agekey" ] && [ ! -L "$D/session.agekey" ]; then
    scp USER@SOURCE_HOST:.config/claude-memory-sync/session.agekey "$D/session.agekey"
  fi
)
```

En ambos equipos, verificá que sea un archivo regular tuyo, fuera de los repos. Compará el destinatario público. Debe ser idéntico. Cada dispositivo genera su propio identificador, así que mantené los archivos `config.json` separados.

```bash
KEY="$HOME/.config/claude-memory-sync/session.agekey"
test -f "$KEY" && test ! -L "$KEY" && chmod 600 "$KEY" && age-keygen -y "$KEY"
```

Desde el repo de trabajo de cada máquina, y solo para el alta inicial, ejecutá lo siguiente. Si elegiste otro remoto, usá su nombre en vez de `origin`. Para un ID local, reemplazá la primera línea completa por `PROJECT=local/tools &&` con el ID que aparece en `memory-sync projects status`.

```bash
PROJECT="$(git remote get-url origin)" &&
memory-sync sessions enable --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --allow "$PROJECT" --confirm-sensitive &&
memory-sync sessions status
```

Cada `sessions enable` **reemplaza** los permisos de sesiones del equipo. Para habilitar todos los proyectos ya autorizados para notas, sustituí `--allow "$PROJECT"` por `--authorize-all` en ese comando. Verificá `enabled`, `authorized`, el mismo `recipient` y distintos valores de `device`.

## Verificar

Probá con datos descartables. Usá A como origen y B como destino. Luego invertí el recorrido.

| Prueba | Acción | Resultado esperado |
| --- | --- | --- |
| Reglas automáticas | Con `allow-all` activo en A y B, creá `team/test-rule.md` con un comentario inocuo dentro de la carpeta de reglas de A. Completá un turno y abrí una sesión nueva en B después de la subida. | La regla aparece en B. Reiniciá Claude para cargarla. Compará el contenido con GitHub. |
| Repo sin remoto | Registrá dos carpetas de distinto nombre del mismo proyecto de prueba en A y B con `--local demo`. Revisá `memory-sync projects status` en las dos. | Ambas indican `local/demo`. Un worktree vinculado usa el mismo ID. `git remote` sigue vacío. |
| Otro remoto | Probá con un repo que tenga solo `upstream` en A y `origin` en B, ambos apuntando al mismo proyecto. | Los ID coinciden. Con varios remotos sin `origin` hay que elegir uno explícitamente. |
| Notas | En un proyecto de prueba pedí que Claude guarde una marca única en memoria nativa. Verificá su ubicación con `/memory`. | El archivo llega al mismo proyecto en B. No aparece en un repo diferente. |
| Sesión | En A decile una segunda marca sin guardarla en memoria. Esperá la subida automática. En B ejecutá `memory-sync sessions resume --latest` y preguntá por ella sin leer archivos. | Recupera la marca en una sesión nueva. Probá otro turno de vuelta a A. |
| Sesión activa | En A, usá un proyecto de prueba autorizado. Mandá una marca y [sincronizá el proyecto](#sincronizar-sesiones-activas) en otra terminal mientras Claude responde. Dejalo abierto. | Si el envío fue rápido, `deferred` puede ser cero. Al terminar la respuesta y los reintentos, la cola se vacía, `synced` coincide con `local` y B recupera la marca. |
| Aprobación por lote | En un perfil de prueba aislado, reuní una decisión explícita y una preferencia. Ejecutá la [vista previa y la aprobación](#aprobar-decisiones-de-todos-los-proyectos). | La vista previa no escribe archivos. Solo se publica la decisión explícita autorizada. La preferencia queda pendiente. |
| Decisiones de revisión | En un proyecto de prueba en A, activá la revisión manual. Mandá el ejemplo de paginación y verificá la lista de pendientes. Aprobalo y abrí el mismo proyecto en B. | La nota se comparte recién al aprobarla. Repetir el backfill no la duplica. |
| Sincronización completa | En un entorno de prueba con permisos acotados, prepará una nota y una regla autorizada. Ejecutá `memory-sync sync-all --dry-run` y después `memory-sync sync-all` desde una carpeta fuera de Git en A y luego en B. | La vista previa deja el remoto intacto. La nota y la regla llegan a B. Los archivos excluidos quedan fuera. |
| Quality Layer | Compará `claude plugin list`, `/hooks` y el contenido de una regla administrada por Quality Layer antes y después. Ejecutá tu revisión habitual en una sesión nueva y otra retomada. | Siguen activos los controles anteriores y las reglas protegidas conservan su contenido original en cada equipo. |

Para probar los hooks, evitá `sync`, `sync-all` y `flush` durante la prueba. Para probar la descarga automática, inspeccioná primero el clon local en B sin ejecutar comandos que consulten GitHub. El plugin no copia la configuración interna de Quality Layer. `resume` inicia el ejecutable `claude` disponible en la terminal. Verificá los controles que dependan de tu lanzador habitual.

## Resolver errores

| Síntoma | Qué hacer |
| --- | --- |
| La CLI no reconoce `doctor` o muestra una versión vieja | Usá `type -a memory-sync` para ubicar el ejecutable y [actualizá la copia instalada](#actualizar) en este equipo. Un `git pull` en el repo público solo actualiza el código fuente. |
| Dos archivos locales del mismo proyecto tienen el mismo UUID | El lote omite esa sesión. Conservá los dos archivos. Verificá las rutas con `memory-sync doctor --json` y ejecutá `memory-sync sessions sync-all --dry-run` en cada carpeta antes de elegir el origen. |
| `sync-all` devuelve código `3` | Revisá el detalle de errores y [conflictos](#diagnóstico-y-conflictos). Si falta un archivo en cola, verificá el proyecto, el perfil de Claude y la ubicación del original con `memory-sync sessions status` en origen. Conservá las copias y reintentá después de corregir la causa. |
| `--memory-only` no puede subir commits anteriores | Revisá los commits sin publicar del clon privado. Este modo bloquea el envío cuando hay cambios previos fuera de su alcance. Verificá su contenido y los permisos antes de decidir qué subir. |
| Quedan decisiones en `held` | El código `0` permite que queden casos para revisión. Verificá las reglas autorizadas, posibles cambios manuales o decisiones distintas sobre el mismo tema, incluso entre proyectos para una regla global. No autorices archivos de Quality Layer para resolver un bloqueo. |
| `learning approve-all` termina con código `3` | Puede haber avances parciales. Consultá los errores y `memory-sync learning list --all` antes de reintentar. El código `1` puede indicar un problema de configuración. |
| No aparece la decisión | Verificá el proyecto y la activación con `memory-sync learning status`. Revisá los pendientes y los permisos globales. Los patrones en inglés y español pueden omitir decisiones implícitas. Repetí la decisión en [formato explícito](#guardar-una-decisión). Las respuestas del asistente, las salidas de herramientas y un sí suelto no alcanzan. |
| `Ambiguous Claude project folder` | Dos rutas detectadas pueden compartir carpeta de Claude, por ejemplo `a.b` y `a-b`. Se omiten para evitar mezclar datos. Revisá las rutas y las memorias antes de separar los clones. |
| Falta una regla | Consultá `memory-sync rules status` en ambos equipos. Verificá `directory`, `allow_all`, `protected`, `excluded` y `skipped`. [Compará con GitHub](#ver-lo-que-llegó-a-github). Si un manifiesto es inválido, revisá la instalación de Quality Layer o Pilot antes de reintentar. |
| `Another memory sync is running` | Dejá terminar la transferencia. Los comandos manuales de reglas esperan hasta 120 s. Consultá `memory-sync rules status` y reintentá el comando que falló. No borres `sync.lock`. |
| `command not found: memory-sync` | Agregá `export PATH="$HOME/.local/bin:$PATH"` a `~/.bashrc` o `~/.zshrc`. Abrí una terminal nueva. Para diagnosticar el wrapper, usá el bloque siguiente. |
| `memory_sync.py` buscado en `~/.local/bin` | Revisá `type -a memory-sync` y `ls -l "$HOME/.local/bin/memory-sync"`. Guardá una copia del enlace o wrapper roto y sacalo de esa ruta antes de repetir la actualización. El instalador conserva wrappers personalizados. |
| `Permission denied (publickey)` o destino vacío | Revisá la clave SSH de GitHub, los permisos del repo privado y que exista un primer commit. Subí a GitHub solo la clave SSH **pública**. |
| Homebrew rechaza las Command Line Tools | Actualizá las herramientas de Apple desde Actualización de software, abrí otra terminal y repetí `brew install age`. |
| Tras actualizar sigue apareciendo la versión anterior | Compará `type -a memory-sync`, `memory-sync version` y `claude plugin list`. Reiniciá Claude y revisá la [recuperación de la actualización](README.md#upgrade-an-existing-installation). |
| `sync` informa cero cambios pero faltan datos | Mirá `project` y `local`, y confirmá la ubicación con `/memory`. Para reglas usá `rules sync`. Para conversaciones revisá `sessions status`. Consultá [directorios personalizados](README.md#custom-memory-directories). |
| `scp` devuelve `Connection refused` | Verificá host, red y servidor SSH del equipo de origen. Una IP de Tailscale por sí sola no garantiza que SSH esté escuchando. |
| `Age identity must be a regular private file` | Revisá propietario, ruta, modo `600` y que no sea un enlace. Compará destinatarios. Generar otra clave no recupera el historial. |
| Falta `origin` o se omitió un repo | Ejecutá `git remote` y `memory-sync projects status`. Revisá `reason`. [Registrá la ruta local o elegí el remoto](#proyectos-sin-origin) según corresponda. |
| Proyecto sin autorización o error de `rev-parse` | Ejecutá `git rev-parse --show-toplevel` y `memory-sync projects status` dentro del proyecto. Revisá raíces, exclusiones y permisos de sesiones por separado. |
| `Transcript changed during comparison` | Revisá `memory-sync version`. Si tenés una versión anterior, [actualizá](#actualizar) y [sincronizá con Claude abierto](#sincronizar-sesiones-activas). Si persiste, revisá `unknown_sessions` y si otro proceso reescribe o reemplaza el archivo. Conservá el original y la cola. |
| Una sesión sigue en `deferred` | Revisá `memory-sync sessions status` en origen. Si falta completar la última línea, se podrá enviar cuando termine de escribirse. Después esperá el reintento automático o ejecutá `memory-sync sessions flush`. Investigá los registros completos inválidos, los archivos truncados o las historias divergentes. Nunca edites la conversación para forzar la subida. |
| `blocked: true` o `unknown` mayor que cero | Revisá `queue`, `unknown_sessions` y el log. Corregí el problema y ejecutá `memory-sync sessions flush` en origen. Si el historial diverge, conservá ambas copias y retomá una bifurcación. |
| Cambió el commit | Revisá `git status --short` y `git rev-parse HEAD`. La advertencia predeterminada permite continuar. El plugin no cambia la rama. |
| Falló un hook | Identificá el plugin y el archivo en `/hooks`. Si la traza menciona Node, revisá `node -v` y `type -a node` en la terminal que lanza Claude. No desactives controles de otros plugins. |

### Diagnóstico y conflictos

```bash
D="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}"
bash "$D/marketplace/plugins/memory-sync/scripts/cli.sh" version
git -C "$D/repo" status -sb
tail -n 40 "$D/sync.log"
find "$D/conflicts" -name conflict.json
```

La carpeta de conflictos y el log pueden no existir todavía. Si hay commits sin subir, revisá `git -C "$D/repo" log --oneline --name-only '@{upstream}..HEAD'`. Revocar el permiso de un proyecto, regla o sesión puede impedir el envío. Guardá una copia antes de resolverlo. Evitá forzar el push, borrar el clon o publicar diagnósticos privados.

Compará ambas copias antes de elegir. Ejecutá **una sola** opción para cada conflicto y reemplazá el nombre de ejemplo. Revisá el resto de los cambios porque el comando también sincroniza los demás archivos autorizados.

| Archivo | Conservar local | Conservar remoto |
| --- | --- | --- |
| Regla | `memory-sync rules sync --file fn-example.md --prefer local` | `memory-sync rules sync --file fn-example.md --prefer remote` |
| Nota del proyecto | `memory-sync sync --file MEMORY.md --prefer local` | `memory-sync sync --file MEMORY.md --prefer remote` |

Cuando falta una regla previamente sincronizada en un lado, se informa un conflicto. Para restaurarla elegí el lado donde existe. Una eliminación de una nota de proyecto sí puede propagarse si el otro lado sigue sin cambios.

### Detener la sincronización

En cada equipo, procesá primero las colas que quieras conservar. Si activaste la captura, ejecutá `memory-sync learning disable`. `memory-sync sessions disable` cancela los trabajos restantes de sesiones. Para retirar el plugin, ejecutá `bash uninstall.sh` desde su código fuente. Conserva clon, configuración, copias locales e historial. No borres la clave si necesitás recuperar conversaciones.

[Referencia de comandos](README.md) · [Plugins de Claude Code](https://code.claude.com/docs/en/plugins/install) · [Hooks](https://code.claude.com/docs/en/hooks) · [SSH con GitHub](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/testing-your-ssh-connection) · [age](https://github.com/FiloSottile/age)

## Referencia de comandos

| Quiero | Dónde | Comando |
| --- | --- | --- |
| Revisar ID y permiso del proyecto | Dentro del proyecto | `memory-sync projects status` |
| Listar registros guardados | Cualquier carpeta | `memory-sync projects list` |
| Registrar un repo sin remotos | Cualquier carpeta | `memory-sync projects add RUTA --local NOMBRE` |
| Elegir un remoto si falta `origin` | Cualquier carpeta | `memory-sync projects add RUTA --remote NOMBRE` |
| Quitar una asociación | Cualquier carpeta | `memory-sync projects remove RUTA` |
| Revisar la configuración sin conexión | Cualquier carpeta | `memory-sync doctor` |
| Consultar las últimas ejecuciones | Cualquier carpeta | `memory-sync doctor --json --history 5` |
| Revisar el alcance antes de sincronizar | Cualquier carpeta | `memory-sync sync-all --dry-run` |
| Sincronizar todo lo autorizado | Cualquier carpeta | `memory-sync sync-all` |
| Sincronizar solo notas de los proyectos detectados | Cualquier carpeta | `memory-sync sync-all --memory-only` |
| Revisar todas las reglas sin habilitar el envío | Cualquier carpeta | `memory-sync rules allow-all --dry-run` |
| Activar y sincronizar las reglas actuales y futuras | Cualquier carpeta | `memory-sync rules allow-all` |
| Volver a los permisos anteriores | Cualquier carpeta | `memory-sync rules disable-all` |
| Mandar y recibir reglas autorizadas | Cualquier carpeta | `memory-sync rules sync` |
| Ver permisos y coincidencias locales | Cualquier carpeta | `memory-sync rules status` |
| Sincronizar `MEMORY.md` y demás notas | Dentro del proyecto | `memory-sync sync` |
| Ver pendientes de todos los proyectos | Cualquier carpeta | `memory-sync learning list --all` |
| Simular la aprobación por lote | Cualquier carpeta | `memory-sync learning approve-all --all --dry-run` |
| Aprobar y publicar las decisiones elegibles | Cualquier carpeta | `memory-sync learning approve-all --all` |
| Revisar decisiones pendientes de un proyecto | Proyecto de origen | `memory-sync learning list` |
| Procesar decisiones nuevas y reintentar la sincronización | Proyecto de origen | `memory-sync learning sync` |
| Buscar decisiones anteriores sin guardarlas | Proyecto de origen | `memory-sync learning backfill --dry-run` |
| Ver conversaciones pendientes | Dentro del proyecto | `memory-sync sessions status` |
| Revisar conversaciones antiguas antes de subirlas | Proyecto de origen | `memory-sync sessions sync-all --dry-run` |
| Sincronizar todas las conversaciones pendientes de un proyecto con Claude abierto | Proyecto de origen | `memory-sync sessions sync-all` |
| Procesar la cola sin esperar | Proyecto de origen | `memory-sync sessions flush` |
| Retomar la última conversación subida | Mismo proyecto en destino | `memory-sync sessions resume --latest` |

**Tres ubicaciones distintas.** El código del plugin vive en el repo público. El proyecto de trabajo se identifica por su remoto Git o por su ID local registrado. El plugin guarda los datos en otro repo **privado**, con un clon dedicado. Para sincronizar un proyecto, abrí su carpeta de trabajo. Evitá ejecutar comandos de proyecto desde el clon del plugin.

En el repo privado, las reglas (`global/rules/`) y las notas (`projects/`) son Markdown en texto plano. Solo se cifran las conversaciones (`sessions/`). Los nombres de proyectos, identificadores e historial Git quedan visibles para quienes acceden al repo. Nunca publiques ese repo ni guardes ahí la clave privada.
