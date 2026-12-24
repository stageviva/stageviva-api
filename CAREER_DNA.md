# Artist DNA y matching: diseño acordado y cálculo propuesto

Estado: implementado como `career-dna-v1`, con despliegue público controlado por
el propietario. El formato anterior se conserva para compatibilidad durante la migración.
Este documento conserva las decisiones de la conversación; no certifica que
la extracción actual de CV o la investigación de instituciones ya funcione correctamente.

## Objetivo

Estimar la preparación por disciplina y la compatibilidad con una oportunidad.
El porcentaje no es una probabilidad de contratación ni una medida objetiva del talento.
Las puntuaciones de capacidad son privadas: solo el propietario puede verlas y corregirlas.
El bailarín puede corregir hechos y preferencias, pero no editar la puntuación calculada.

## Implementación

- `career_dna.py`: nueve familias, referencias independientes por programa/campus
  y producción, formación/roles/logros, tiempo profesional solapado y fechas parciales.
- `institution_research.py`: búsqueda web con fuentes verificadas, currículo y
  nivel por estilo, compañía numérica y contexto exacto. No transmite CVs a la búsqueda.
- `storage.py`: caché SQLite persistente, prioridades de nuevas altas sobre migración,
  recuperación de trabajos y correcciones del propietario protegidas.
- `career_matching.py`: estilos 80%, deseables 20%, preferencias, obligaciones,
  alternativas de casting y datos desconocidos sin falsos porcentajes completos.
- `career_rollout.py`: adaptación pública sin divulgar capacidad privada por estilo.
- `api.py`: preguntas factuales locales en tandas, edición y control de activación;
  no se exige aprobación rutinaria de cada escuela/compañía.
- `artist_intelligence.py`: lectura de tablas Word, encabezados, pistas de formato,
  OCR complementario acotado y conservación de hechos entre las dos revisiones.
- `test_career_dna.py`: 100 perfiles sintéticos variados, aislamiento entre estilos,
  caché, privacidad, requisitos, preferencias y regresiones de extracción.

La referencia profesional más fuerte puede sustituir la educativa; los incrementos
por años y roles son por disciplina. Por encima de 90 se reducen progresivamente
los incrementos para evitar saturación. Las estimaciones automáticas llegan como
máximo a 99; el propietario puede corregir hasta 100. No se penaliza sobrecualificación.

La investigación respeta los límites existentes (20 búsquedas institucionales/día,
100 auditorías de registros/día y presupuesto global configurado). No se reinician
contadores ni se amplían presupuestos. Cada investigación agrupa hasta nueve estilos.
Una cuota agotada es una espera operativa, no evidencia de un nivel bajo.
Una búsqueda sin evidencia suficiente termina como incierta y permite aclaraciones;
no se promete un número fiable para un dato imposible de verificar.

## Disciplinas

Ballet, Contemporáneo, Jazz, Comercial, Danzas urbanas, Ballroom y latinos,
Tap, Interpretación y Canto.

Conservar especialidades por separado: puntas, house, breaking, salsa, etc.
Una puntuación familiar no acredita automáticamente todas sus especialidades.
Cruise es un entorno de trabajo. Teatro musical es una combinación de disciplinas.
Normalizar sinónimos sin transferir capacidad entre estilos distintos.

## Base de formación conservada

| Etapa en programa de Ballet | Ballet | Contemporáneo | Jazz |
|---|---:|---:|---|
| Recreativa/básica | 15–25 | 10–20 | Pendiente de acordar |
| Continuada/intermedia | 30–40 | 20–35 | Pendiente de acordar |
| Profesional: etapa inicial | 40–50 | 35–45 | 30–40 según evidencia |
| Profesional: etapa avanzada | 50–60 | 45–55 | 40–60 según evidencia |
| Graduado: programa sólido | 55–65 | 50–60 | 40–70 según evidencia |
| Graduado: nivel alto | 60–70 | 55–65 | 40–70 según evidencia |
| Graduado: excepcional | 65–75 | 60–70 | 40–70 según evidencia |

Contemporáneo requiere evidencia del programa y puede igualar Ballet si tiene
profundidad comparable. Para Jazz en graduados de Ballet: 40 provisional sin
detalles; 40–55 con programa sólido; 50–70 con evidencia individual específica.
El mínimo provisional no se mantiene si sabemos que no hubo formación en Jazz.
Mencionar Jazz sin evidencia adicional no justifica el extremo alto.

Referencias propuestas para graduados de otros programas:

| Disciplina | Escuela de Contemporáneo | Teatro musical | Escuela de Jazz |
|---|---:|---:|---:|
| Ballet | 40–65 | 30–60 | 35–60 |
| Contemporáneo | 55–75 | 30–60 | 40–65 |
| Jazz | 30–60 | 55–75 | 55–75 |
| Comercial | Según programa | 35–65 | 35–65 |
| Tap | Según programa | 30–65 | Según programa |
| Interpretación | Según programa | 50–75 | Según programa |
| Canto | Según programa | 50–75 | Según programa |

En otras formaciones especializadas, la disciplina principal usa 55–65
(programa sólido), 60–70 (alto) o 65–75 (excepcional). Las secundarias necesitan
evidencia propia. Estas son hipótesis para calibrar, no hechos sobre todas las escuelas.

La posición dentro del rango incluye repertorio de estudiante, dificultad y
responsabilidad de los papeles, premios, competiciones y formación adicional.
No volver a sumar esos mismos méritos después. Participar no equivale a ganar.
No sumar bases de varias escuelas: usar la referencia relevante más sólida.
La negrita/asteriscos aportan pistas sobre especialización solo si su significado
está claro; no tratar decoración o notas al pie como pruebas de dominio.

## Trayectoria profesional: decisiones conservadas

La trayectoria profesional puede establecer una base superior a la formación,
también para artistas sin college. Investigar compañía/producción, disciplina,
puesto, trabajo efectivamente realizado, fechas, continuidad y repertorio del periodo.
No atribuir todo el repertorio de la compañía a todos sus integrantes.

Referencias propuestas: profesional sólido 60–70, alto 70–80, excepcional 80–90.
Un crédito breve no basta para justificar el extremo alto.

| Tiempo profesional relevante | Ajuste propuesto |
|---|---:|
| Menos de 6 meses | +1–3 |
| 6 meses a menos de 1 año | +3–5 |
| 1 a menos de 2 años | +5–8 |
| 2 a menos de 3 años | +8–11 |
| 3 a menos de 5 años | +11–15 |
| 5 a menos de 8 años | +15–18 |
| 8 años o más | +18–20 |

Roles: elenco +0, destacado ocasional +1–2, solista recurrente +3–4,
principal/protagonista recurrente +5–6; contexto y funciones deben respaldarlo.
No duplicar periodos simultáneos ni contar como realizado un contrato futuro.
Trabajo profesional no equivale exclusivamente a trabajo pagado: conservar por
separado condición profesional, condición de estudiante, pago y trabajo escénico.

La transformación final cerca de 100 sigue pendiente de calibración para evitar
que compañías, años y roles cuenten dos veces la misma exigencia o saturen la escala.
No presentar esta propuesta como fórmula de capacidad validada.

## Secuencia de análisis

1. Extraer hechos del CV y conservar las citas y señales visuales pertinentes.
2. Separar programas profesionales, cursos, estado de finalización y créditos.
3. Reutilizar investigaciones de escuela/programa y compañía/periodo/disciplina;
   investigar las desconocidas con fuentes y confianza. No requiere aprobación rutinaria.
4. Esperar esa investigación antes de calcular el DNA numérico y sus matches.
   El usuario puede completar foto/preguntas o salir; el trabajo continúa en servidor.
5. Si una investigación no puede concluir, indicar el dato pendiente y pedir solo
   una aclaración útil; no dejar un spinner infinito ni inventar una puntuación.
6. Calcular cada estilo por reglas versionadas y hechos respaldados. La IA no
   improvisa libremente números. Guardar origen explícito/inferido, confianza y explicación.

## Contrato de datos para el nuevo matching

Cada requisito guarda: id estable, categoría, texto original, fuente, importancia
(obligatorio/deseable/incierto), disciplina o especialidad, comparación aplicable
y evaluación (cumple/no cumple/desconocido/no aplica).

Cada preferencia guarda: respuesta explícita del bailarín, fecha, valor, importancia
(flexible/fuerte/no negociable) y territorio o ámbito al que se refiere.
No deducir preferencias de nacionalidad, escuela, foto o domicilio antiguo.

Separar ubicación del trabajo, lugar de audición y posible gira.
No confundir residencia actual, nacionalidad y derecho a trabajar en un país.
Las alternativas de casting son ramas OR: basta cumplir una rama completa;
los requisitos conjuntos dentro de una rama son AND. No mezclar sus límites.

## Cálculo matemático de compatibilidad propuesto

Variables siempre entre 0 y 1 salvo puntuaciones por estilo (1–100).
Las ponderaciones de esta sección son una propuesta de implementación elegida
para hacer operativas las preferencias; necesitan validación antes de activarse.

### A. Estilos: componente principal

Para cada estilo solicitado, con capacidad a y exigencia r:

    ajuste_estilo(a, r) = max(0, 1 - max(0, r - a) / 40)

Superar el nivel requerido no resta puntos. Un estilo esencial pesa 2 y uno
preferido pesa 1; si la oferta no distingue importancia, todos pesan igual.
No sumar por estilos del bailarín que la oportunidad no solicita.
Una disciplina mencionada sin exigencia numérica respaldada queda pendiente,
no se convierte automáticamente en requisito 65 o 80.

    S = media ponderada de ajuste_estilo

La puntuación de estilo ya incorpora preparación y trayectoria. Se elimina el
antiguo bloque universal 70% estilos / 30% experiencia.

### B. Requisitos deseables de la oferta

    R = media ponderada del cumplimiento de preferencias documentadas

Improvisación, partnering, repertorio, lenguas u otras capacidades pueden puntuar
solo cuando la oferta las valora y existe evidencia del bailarín. Cumple=1,
no cumple confirmado=0. Los niveles parciales necesitan una comparación definida;
la IA no puede inventar un 0,7 de cumplimiento.
Una duración profesional deseable explícita usa min(años_relevantes/años_pedidos,1).
No otorgar un segundo bonus general por los mismos años ya incluidos en el estilo.
No repetir una misma capacidad dentro del bloque de estilos y del bloque R.
Duplicados de la misma condición se cuentan una sola vez.
Pesos: deseable destacado=2, deseable normal=1; sin distinción, iguales.

    B = 0,80*S + 0,20*R

Si no hay requisitos adicionales deseables aplicables, B=S.
Si no hay ningún estilo puntuable, no se puede generar un porcentaje global
basándose exclusivamente en requisitos secundarios.

### C. Preferencias del bailarín

Medir conflictos solo contra preferencias expresas. Prioridades: ubicación del
trabajo, disposición a viajar/reubicarse, tipo de contrato, disponibilidad flexible,
duración o compensación cuando el bailarín las haya indicado.

Para cada preferencia: sin conflicto=0; conflicto explícito=1. Un conflicto parcial
solo se usa cuando se puede evaluar de forma definida. Peso flexible=1, fuerte=2.

    P = media ponderada de conflictos conocidos
    M = redondear(100*B*(1 - 0,25*P))

Sin preferencias aplicables, P=0. Los conflictos suaves pueden reducir como máximo
el 25% del encaje base; no sustituyen el predominio de los estilos.
Ejemplo comprobado: S=0,90, R=1, B=0,92; P=0 -> 92; P=1 -> 69.
La cercanía se evalúa contra la región elegida por el bailarín, no donde nació.
No hace falta dirección exacta. No asumir el alcance de «mi región»: preguntarlo.
Una audición lejana no implica que la ubicación habitual del trabajo sea lejana.
Si acepta trabajo internacional, la distancia por sí sola no resta.

### D. Condiciones obligatorias: control independiente

Altura, experiencia mínima, restricciones de casting, permisos de trabajo,
fechas o capacidades solo son excluyentes cuando la fuente los exige expresamente.
No inferir género, derechos de trabajo, medidas ni elegibilidad desde una foto,
nombre o puntuación. Utilizar hechos/confirmaciones proporcionados para ese fin.

Si una condición obligatoria se incumple de forma confirmada, resultado
«No cumple un requisito obligatorio», sin porcentaje global de recomendación.
Mantener el encaje técnico separado para explicar la diferencia.
Una preferencia del bailarín marcada explícitamente como no negociable sigue
el mismo tratamiento; una preferencia flexible solo modifica la afinidad.

### E. Información desconocida

Desconocido no es cero, no demuestra incumplimiento y no se convierte en «cumple».
No renormalizar únicamente los factores favorables conocidos para mostrar un 100%.
Calcular intervalo inferior/superior usando límites matemáticos, sin guardar
esos límites como si fueran capacidad real del bailarín.
Si falta un estilo solicitado puntuable, una obligación o un dato que pueda alterar
el porcentaje más de 5 puntos, devolver «Pendiente de confirmar», intervalo y pregunta.
Para huecos menores, mostrar solo un intervalo provisional; un porcentaje definitivo
requiere los factores aplicables resueltos. No bloquear otros matches ya completos.
La opción «Prefiero no responder» se respeta y no vuelve a preguntarse indefinidamente.

## Preguntas para completar el perfil

Preguntar únicamente datos ausentes, ambiguos o desactualizados. Primero revisar CV,
respuestas anteriores, investigación y correcciones. Separar hechos de preferencias.

Preguntas generales imprescindibles:
- Todas sus disciplinas, especialidades y cuáles considera principales. Añadir
  una disciplina no asigna automáticamente un nivel alto.
- Programa y finalización cuando no estén claros.
- Trabajo profesional frente a estudiante, funciones y fechas cuando sean ambiguos.
- Ubicación actual, disponibilidad y disposición a viajar/reubicarse.
- Países/regiones deseados, qué entiende por «mi región» y si es preferencia o límite.
- Tipos de trabajo y otras condiciones que realmente le importan.
- Derechos de trabajo por territorio cuando sean relevantes; no sustituirlos por nacionalidad.

Preguntas dirigidas solo cuando afectan a ofertas pertinentes:
- Improvisación, partnering/puntas u otra especialidad no acreditada en el CV.
- Altura o parámetros explícitos de casting, sin inferencias visuales.
- Experiencia relevante y duración si impiden comprobar un mínimo solicitado.
- Lenguas, disponibilidad concreta u otra condición ausente.

Agrupar hasta cuatro preguntas breves por tanda y reutilizar las respuestas.
Priorizar: obligaciones -> estilos sin resolver -> preferencias -> deseables.
No preguntar por cada actuación si el tipo y contexto ya están claros.
Las preguntas nunca exponen las puntuaciones privadas ni solicitan al bailarín
que se asigne un número de capacidad.

## Condiciones para implementar y activar

Esta especificación sustituye el diseño de matching previo, no los datos de
producción de forma automática. Primero resolver la pérdida de evidencia del CV.
Después implementar adaptadores de datos y el cálculo en modo privado, evaluar
casos con datos conocidos/desconocidos, preferencias regionales y restricciones,
y comparar resultados con CV/ofertas reales. Mantener el cálculo masivo pausado
hasta calibrar la valoración de capacidad. No lanzar investigaciones o migraciones
adicionales ni cambiar presupuestos al guardar este documento.

Evidence extraction follow-up:
- Source fragments have document-bound svref identifiers. The model cites IDs;
  storage resolves them to literal text before grounding. Foreign/stiched quotes
  remain rejected, with owner-only rejection diagnostics.
- CV extraction uses an artist-only private schema so opportunity conditions do
  not crowd out programmes and performing credits. Unknown styles remain valid
  research inputs; no institution prestige is invented during extraction.
- A CV in matching may await evidence research. Private repairs block only active
  CV extraction, with source/signature checks before saving, avoiding deadlock.
- Public career matching and bulk migration remain paused pending real calibration.

## Fuentes bloqueadas: investigación citada alternativa

La investigación de instituciones conserva dos vías con procedencia distinta:
lectura directa de páginas y un informe factual del buscador web alojado de IA.
Si el servidor no puede leer las fuentes, una única búsqueda alternativa genera
un informe con anotaciones de citas del proveedor. Solo se aceptan párrafos
acotados atribuidos a una URL pública concreta por esas anotaciones; los enlaces
escritos por el modelo sin anotación no cuentan. Una extracción separada utiliza
referencias vinculadas a esos párrafos. Las páginas actuales legibles prevalecen
sobre resúmenes indexados. Se conservan las restricciones de programa/campus,
las disciplinas por separado y la corroboración primaria e independiente para
las categorías superiores y niveles de compañías.

Estos resultados se guardan como estimaciones provisionales de confianza limitada,
con método `hosted_citations`, URL, resumen y referencia de respuesta del proveedor.
Un resumen no se presenta entre comillas como si fuera una cita externa literal.
La caché y las correcciones del propietario siguen aplicándose; una compañía
pendiente no invalida una base educativa disponible. No se envían CVs ni datos
personales al buscador: solo institución, contexto del programa y disciplinas.

Cada investigación sigue limitada a tres operaciones de IA como máximo: búsqueda
inicial, informe citado alternativo si hace falta y extracción final. Se mantienen
los límites de 100 investigaciones y 500 operaciones diarias y la prioridad de las
altas nuevas. Las pruebas no activan por sí mismas el matching numérico público.
