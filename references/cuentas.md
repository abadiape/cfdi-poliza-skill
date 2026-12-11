# Example accounts — professional review required

The defaults are illustrative: `6000-001` expense, `1190-001` IVA,
`1185-001` IEPS and `2010-001` supplier. Both PUE and PPD credit the
supplier; PUE alone is not proof of payment. No bank movement or payment
complement is produced.

The bundled [`accounts.csv`](../accounts.csv) is an editable example. To supply
a different chart, use a UTF-8 CSV with exactly these headers and all four
keys, once each:

```csv
key,account
gasto,6000-001
iva,1190-001
ieps,1185-001
prov,2010-001
```

Run `python scripts/mapper.py invoice.json --chart accounts.csv`. Missing,
duplicate, unknown or empty entries cause an error without CSV output.
The batch command currently uses the defaults. Account selection,
deductibility, tax creditability and the ERP's import format require review.
