| # | Consulta | ¿Validó? | Tokens (entrada / salida) | Costo USD | Latencia ms |
|---|---|---|---|---|---|
| 1 | Reclamo claro con lote (planitud, línea detenida) | Sí (1 int.) | 819 / 269 | 0.002164 | 2387 |
| 2 | Pedido de certificado con lote | Sí (1 int.) | 778 / 242 | 0.001988 | 2174 |
| 3 | Reclamo sin lote ni mediciones (espesor); menciona solo la OC | Sí (1 int.) | 791 / 254 | 0.002061 | 2293 |
| 4 | Consulta CONFUSA (mezcla reclamo y certificado, sin datos) | Sí (1 int.) | 766 / 234 | 0.001936 | 2534 |
| 5 | Consulta FUERA DE TEMA (búsqueda laboral) | Sí (1 int.) | 764 / 207 | 0.001799 | 2109 |
| | **Promedio** | **100%** | **784 / 241** | **0.001990** | **2299** |
