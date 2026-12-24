# Catálogo de preguntas del perfil

Aplicado a los datos que faltan después de leer el CV. Las puntuaciones no se preguntan ni se muestran al bailarín. Los datos conocidos se conservan; una respuesta sobre un crédito no se aplica automáticamente a todos los demás.

| Si falta… | Pregunta | Respuesta |
|---|---|---|
| Escuela de una formación declarada | ¿Dónde hiciste esta formación? | Texto |
| Programa concreto | ¿Qué curso hiciste en [escuela]? | Texto |
| Etapa alcanzada | ¿Qué etapa completaste en [escuela]? | Básica, intermedia, profesional inicial, profesional avanzada, graduado/a, prefiero no decirlo |
| Si un crédito fue profesional o estudiantil | ¿[Producción] fue trabajo profesional o una actuación de estudiante? | Profesional remunerado, profesional no remunerado, estudiante, docencia/no actuación, prefiero no decirlo |
| Género de una actuación concreta que realmente sigue desconocido | ¿Qué estilos interpretaste en [producción]? | Selección múltiple: ballet, contemporáneo, jazz, comercial, urbano, ballroom/latinos, tap, actuar, canto |
| Solo la parte de danza de un crédito que ya dice cantante/actor | ¿Qué estilos de danza interpretaste en [producción]? | Selección múltiple de las siete familias de danza; conservar canto/actuación conocidos |
| Inicio de un contrato sin ninguna fecha legible | ¿Cuándo empezó tu trabajo en [producción]? | Fecha; se conservan los años/meses ya indicados en el CV sin exigir precisión inventada |
| Final de un contrato sin ninguna fecha legible | ¿Cuándo terminó tu trabajo en [producción]? | Fecha o Present; se puede omitir |
| Ninguna disciplina identificada en CV ni currículo | ¿Qué disciplinas entrenas o interpretas? | Selección múltiple de las nueve familias |
| Lugar actual, nacionalidad o permisos de trabajo | Pregunta específica del dato faltante | Texto u opciones existentes; no inferir nacionalidad del idioma, nombre o apariencia |
| Disponibilidad, movilidad o contratos deseados | Pregunta específica de preferencia | Opciones existentes; no repetir preferencias ya dadas |
| Idioma, partnering u otro requisito material | Pregunta sobre ese requisito, solo si una oportunidad relevante lo necesita | Opciones correspondientes; no volver a preguntar aptitudes ya documentadas |

Reglas:

- No preguntar por los estilos de un diploma multidisciplinar cuando corresponde investigarlos en su currículo. Si falta escuela, curso o etapa, preguntar ese dato primero.
- No generar preguntas de actuación para credenciales docentes.
- No pegar párrafos del CV en la pregunta: usar un nombre breve de escuela o producción.
- Priorizar formación/clasificación pendiente y datos prácticos del perfil antes de detalles opcionales de créditos; mostrar tandas de hasta cuatro preguntas.
- «Prefiero no decirlo» es exclusivo en selección múltiple.
- «Continuar más tarde» guarda las respuestas ya escritas.
- Reconocer estilos y especialidades marcados con * como evidencia del CV; no convertir una habilidad listada en un nivel sin base formativa o profesional.
- Los cambios de edad y los tiempos de carga de matches quedan expresamente fuera de esta entrega.

Implementación: profile_fact_rules.py, evidence_scoring.py y api.py. Esta lista se puede ampliar o ajustar con el propietario sin pedir al usuario que puntúe su propia capacidad.
