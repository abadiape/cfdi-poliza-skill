# Cuentas de ejemplo — requieren revisión profesional

Las cuentas predeterminadas son ilustrativas: `6000-001` gasto, `1190-001` IVA,
`1185-001` IEPS, `2010-001` proveedor, `2140-001` ISR retenido por pagar y
`2145-001` IVA retenido por pagar. En ingresos PUE y PPD se acredita al
proveedor; en egresos se invierte el asiento. PUE no demuestra el pago y no se
genera movimiento bancario ni complemento de pago.
Estas cuentas ilustrativas deben corresponder al catálogo del cliente; los
renglones de retención usan cuentas de pasivo por enterar.

El [`accounts.csv`](../accounts.csv) incluido es editable. Un CSV UTF-8 debe
contener las cuatro claves obligatorias, una vez cada una; opcionalmente puede
incluir ambas claves de retención. Si se omiten, se usan sus valores
predeterminados:

```csv
key,account
gasto,6000-001
iva,1190-001
ieps,1185-001
prov,2010-001
ret_isr,2140-001
ret_iva,2145-001
```

Usa `python scripts/mapper.py invoice.json --chart accounts.csv` o
`python scripts/batch.py carpeta --chart accounts.csv`. Se rechazan claves
faltantes, duplicadas, desconocidas o vacías y catálogos con solo una de las
dos claves de retención. La selección de cuentas, deducibilidad, acreditamiento
y formato de importación al ERP requieren revisión.

Para USD se convierte cada componente a MXN con el tipo de cambio del CFDI o
`--fx-rate`; el tipo del CFDI puede diferir del usado por contabilidad. Las
columnas `Moneda`, `TipoCambio` e `ImporteOriginal` identifican los importes
originales USD y quedan vacías para MXN. En lotes `--fx-rate` solo afecta USD;
no se calculan diferencias cambiarias al pagar ni revaluaciones de saldos.
