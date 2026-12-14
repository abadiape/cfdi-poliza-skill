"""Synthetic CFDI 4.0 fixture generator (fake RFCs, fake UUIDs, unsigned)."""
from decimal import Decimal as D, ROUND_HALF_UP
import os
q=lambda x:str(D(x).quantize(D("0.01"),ROUND_HALF_UP))
NS='xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.sat.gob.mx/cfd/4 http://www.sat.gob.mx/sitio_internet/cfd/4/cfdv40.xsd"'
def tfd(u): return f'<cfdi:Complemento><tfd:TimbreFiscalDigital xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" xsi:schemaLocation="http://www.sat.gob.mx/TimbreFiscalDigital http://www.sat.gob.mx/sitio_internet/cfd/TimbreFiscalDigital/TimbreFiscalDigitalv11.xsd" Version="1.1" UUID="{u}" FechaTimbrado="2026-03-10T10:00:05" RfcProvCertif="SPR190613I52" SelloCFD="FAKE" NoCertificadoSAT="00001000000500000000" SelloSAT="FAKE"/></cfdi:Complemento>'
def inv(n,uuid,*,lines,tipo="I",metodo="PUE",forma="03",moneda="MXN",tc=None,disc_doc=True,
        rel=None,timbre=True,total_override=None,version="4.0",drop_taxes=False):
    # lines: (desc,qty,price,disc,[(imp,tipoF,tasa,kind)]) kind T/R ; imp code 001/002/003; tasa str or None(Exento)
    sub=D(0);dsc=D(0);tr={};rt={};cx=""
    for d,qt,p,ds,taxes in lines:
        imp=D(qt)*D(p);sub+=imp;dsc+=D(ds);base=imp-D(ds)
        tx=""
        if taxes:
            tt="";rr=""
            for code,tf,tasa,kind in taxes:
                if tasa is None:
                    tt+=f'<cfdi:Traslado Base="{q(base)}" Impuesto="{code}" TipoFactor="Exento"/>';continue
                # IEPS is part of the base for IVA
                b=base
                if code=="002" and any(c=="003" and k=="T" and t_ for c,_,t_,k in taxes): 
                    b=base+base*D(next(t_ for c,_,t_,k in taxes if c=="003"))
                a=(b*D(tasa)).quantize(D("0.01"),ROUND_HALF_UP)
                node=f'Base="{q(b)}" Impuesto="{code}" TipoFactor="{tf}" TasaOCuota="{tasa}" Importe="{q(a)}"'
                if kind=="T": tt+=f'<cfdi:Traslado {node}/>';tr[(code,tasa)]=tr.get((code,tasa),(D(0),D(0)));tr[(code,tasa)]=(tr[(code,tasa)][0]+b,tr[(code,tasa)][1]+a)
                else: rr+=f'<cfdi:Retencion {node}/>';rt[(code,tasa)]=rt.get((code,tasa),(D(0),D(0)));rt[(code,tasa)]=(rt[(code,tasa)][0]+b,rt[(code,tasa)][1]+a)
            tx="<cfdi:Impuestos>"+(f"<cfdi:Traslados>{tt}</cfdi:Traslados>" if tt else "")+(f"<cfdi:Retenciones>{rr}</cfdi:Retenciones>" if rr else "")+"</cfdi:Impuestos>"
            obj="02"
        else: obj="01" if not taxes and tipo!="I" else "01"
        if taxes: obj="02"
        dattr=f' Descuento="{q(ds)}"' if D(ds)>0 else ""
        cx+=f'<cfdi:Concepto ClaveProdServ="80101500" Cantidad="{qt}" ClaveUnidad="E48" Unidad="Servicio" Descripcion="{d}" ValorUnitario="{q(p)}" Importe="{q(imp)}"{dattr} ObjetoImp="{obj}">{tx}</cfdi:Concepto>'
    ttr=sum(a for _,a in tr.values()) if tr else D(0); trt=sum(a for _,a in rt.values()) if rt else D(0)
    total=sub-dsc+ttr-trt
    if total_override: total=D(total_override)
    gi=""
    if (tr or rt) and not drop_taxes:
        a=""
        if rt: a+=f'<cfdi:Retenciones>'+"".join(f'<cfdi:Retencion Impuesto="{c}" Importe="{q(v[1])}"/>' for (c,_),v in rt.items())+"</cfdi:Retenciones>"
        if tr: a+=f'<cfdi:Traslados>'+"".join(f'<cfdi:Traslado Base="{q(v[0])}" Impuesto="{c}" TipoFactor="Tasa" TasaOCuota="{t}" Importe="{q(v[1])}"/>' for (c,t),v in tr.items())+"</cfdi:Traslados>"
        gi=f'<cfdi:Impuestos'+(f' TotalImpuestosRetenidos="{q(trt)}"' if rt else "")+(f' TotalImpuestosTrasladados="{q(ttr)}"' if tr else "")+f'>{a}</cfdi:Impuestos>'
    elif any(t is None for *_,tx in lines for _,_,t,_ in (tx or [])): gi='<cfdi:Impuestos><cfdi:Traslados><cfdi:Traslado Base="1000.00" Impuesto="002" TipoFactor="Exento"/></cfdi:Traslados></cfdi:Impuestos>'
    at=f' TipoCambio="{tc}"' if tc else ""
    pm=f' MetodoPago="{metodo}" FormaPago="{forma}"' if tipo in "IE" else ""
    da=f' Descuento="{q(dsc)}"' if (dsc>0 and disc_doc) else ""
    relx=f'<cfdi:CfdiRelacionados TipoRelacion="01"><cfdi:CfdiRelacionado UUID="{rel}"/></cfdi:CfdiRelacionados>' if rel else ""
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<cfdi:Comprobante {NS} Version="{version}" Serie="F" Folio="{n}" Fecha="2026-03-10T09:30:00" SubTotal="{q(sub)}"{da} Moneda="{moneda}"{at} Total="{q(total)}" TipoDeComprobante="{tipo}" Exportacion="01"{pm} LugarExpedicion="44100" Sello="FAKE" NoCertificado="00001000000500000000" Certificado="FAKE">{relx}<cfdi:Emisor Rfc="EKU9003173C9" Nombre="ESCUELA KEMPER URGATE" RegimenFiscal="601"/><cfdi:Receptor Rfc="XAXX010101000" Nombre="CLIENTE DE PRUEBA SA DE CV" DomicilioFiscalReceptor="44100" RegimenFiscalReceptor="601" UsoCFDI="G03"/><cfdi:Conceptos>{cx}</cfdi:Conceptos>{gi}{tfd(uuid) if timbre else ""}</cfdi:Comprobante>\n'
IVA=[("002","Tasa","0.160000","T")]
def U(i): return f"A1B2C3D4-0000-4000-8000-{i:012d}"
F={}
F["01_iva16_estandar"]=inv(101,U(1),lines=[("Servicios de consultoria",1,"10000.00","0",IVA)])
F["02_iva16_descuento"]=inv(102,U(2),lines=[("Servicios de desarrollo de software",1,"10000.00","1000.00",IVA)])
F["03_iva_ieps"]=inv(103,U(3),lines=[("Bebida con azucar",10,"100.00","0",[("003","Tasa","0.080000","T"),("002","Tasa","0.160000","T")])])
F["04_retenciones_honorarios"]=inv(104,U(4),lines=[("Honorarios profesionales",1,"10000.00","0",IVA+[("002","Tasa","0.106667","R"),("001","Tasa","0.100000","R")])])
F["05_ppd_credito"]=inv(105,U(5),metodo="PPD",forma="99",lines=[("Servicios a credito",1,"5000.00","0",IVA)])
F["06_egreso_nota_credito"]=inv(106,U(6),tipo="E",rel=U(1),lines=[("Devolucion parcial",1,"2000.00","0",IVA)])
F["07_usd_tipo_cambio"]=inv(107,U(7),moneda="USD",tc="17.2500",lines=[("Licencia de software",1,"1000.00","0",IVA)])
F["08_iva_tasa_cero"]=inv(108,U(8),lines=[("Alimentos tasa cero",1,"3000.00","0",[("002","Tasa","0.000000","T")])])
F["09_iva_exento"]=inv(109,U(9),lines=[("Servicio exento",1,"1000.00","0",[("002","Exento",None,"T")])])
F["10_varios_conceptos"]=inv(110,U(10),lines=[("Concepto A",3,"333.33","0",IVA),("Concepto B",2,"1250.50","100.00",IVA)])
F["11_traslado_tipo_T"]=inv(111,U(11),tipo="T",lines=[("Flete",1,"0.00","0",None)])
F["12_pago_tipo_P_stub"]=inv(112,U(12),tipo="P",lines=[("Pago",1,"0.00","0",None)])
F["13_nomina_tipo_N_stub"]=inv(113,U(13),tipo="N",lines=[("Pago de nomina",1,"0.00","0",None)])
F["90_err_totales_no_cuadran"]=inv(190,U(90),total_override="9999.99",lines=[("Servicio",1,"10000.00","0",IVA)])
F["91_err_version_33"]=inv(191,U(91),version="3.3",lines=[("Servicio",1,"1000.00","0",IVA)])
F["92_err_sin_timbre"]=inv(192,U(92),timbre=False,lines=[("Servicio",1,"1000.00","0",IVA)])
F["93_err_doctype_xxe"]=inv(193,U(93),lines=[("Servicio",1,"1000.00","0",IVA)]).replace('?>\n','?>\n<!DOCTYPE x [<!ENTITY a "boom">]>\n',1).replace('Servicio','Servicio &a;',1)
os.makedirs("xml",exist_ok=True)
for k,v in F.items(): open(f"xml/{k}.xml","w",encoding="utf-8").write(v)
