import re
import sys
import time
from pathlib import Path
from datetime import datetime

# devCt: asegura que la raiz del proyecto este siempre en sys.path al correr como script o dentro del contenedor
projectRoot = str(Path(__file__).resolve().parent.parent)
if projectRoot not in sys.path:
    sys.path.insert(0, projectRoot)

from src.config import Config
from src.services.MonthlyReportService import MonthlyReportService
from src.services.DailyAlertService import DailyAlertService
from src.services.ExcelExportService import ExcelExportService
from src.utils.mailUtils import sendMailOffice365

def extractDiscrepancyValue(discrepancyText: str) -> str:
    match = re.search(r"\((-?\d+)\)", str(discrepancyText))
    return match.group(1) if match else str(discrepancyText)

def _buildSegmentSectionHtml(
    segmentTitle: str,
    singularLabel: str,
    pluralLower: str,
    titleClass: str,
    metrics: dict,
    segmentCompDf,
    summaryLookup: dict
) -> str:
    # devCt: construir encabezado de 5 tarjetas y sus 2 tablas de observacion de forma uniforme para tiendas y agentes
    partialRowsHtml = ""
    partialCount = 0
    zeroActiveRows = []

    if not segmentCompDf.empty:
        hasDiscrepancy = segmentCompDf["discrepancias"].astype(str).str.startswith("Discrepancia")
        activeCamsSeries = segmentCompDf["total de camaras activas"].fillna(0).astype(int)
        discDf = segmentCompDf[hasDiscrepancy]

        for _, row in discDf.iterrows():
            discStr = extractDiscrepancyValue(row["discrepancias"])
            try:
                discVal = int(discStr)
            except ValueError:
                discVal = 0

            if discVal <= 0:
                continue

            activeCams = int(activeCamsSeries.loc[row.name])
            if activeCams > 0:
                partialCount += 1
                partialRowsHtml += f"""
        <tr>
            <td style="padding: 7px; border: 1px solid #ddd;">{row['ceco']}</td>
            <td style="padding: 7px; border: 1px solid #ddd;">{row['tienda']}</td>
            <td style="padding: 7px; border: 1px solid #ddd; text-align: center;">{activeCams}</td>
            <td style="padding: 7px; border: 1px solid #ddd; text-align: center;">{row['total de camaras segun el listado']}</td>
            <td style="padding: 7px; border: 1px solid #ddd; text-align: center; color: #c00000; font-weight: bold;">{discVal}</td>
        </tr>
        """
            else:
                cecoKey = str(row["ceco"]).strip()
                alertInfo = summaryLookup.get(cecoKey, {
                    "tiempo": "sin dato",
                    "estado": "OFFLINE / SIN REPORTE",
                    "detalle": "dvr sin comunicacion o sin grabacion activa"
                })
                tiempoStr = alertInfo["tiempo"]
                estadoStr = alertInfo["estado"]

                if "mas de 48 horas" in tiempoStr.lower():
                    priority = 0
                elif "OFFLINE / SIN REPORTE (>24H)" in estadoStr:
                    priority = 1
                elif "NO GRABA NINGUN CANAL" in estadoStr:
                    priority = 2
                elif "SIN REPORTE (>60 MIN)" in estadoStr:
                    priority = 3
                else:
                    priority = 4

                zeroActiveRows.append({
                    "priority": priority,
                    "ceco": cecoKey,
                    "tienda": row["tienda"],
                    "listado": row["total de camaras segun el listado"],
                    "tiempo": tiempoStr,
                    "estado": estadoStr,
                    "detalle": alertInfo["detalle"]
                })

    if not partialRowsHtml:
        partialRowsHtml = f'<tr><td colspan="5" style="padding: 10px; border: 1px solid #ddd; text-align: center; color: #555;">No se registran {pluralLower} con discrepancias y camaras activas mayores a 0.</td></tr>'

    zeroActiveRows.sort(key=lambda item: (item["priority"], item["ceco"]))
    zeroActiveRowsHtml = ""
    if not zeroActiveRows:
        zeroActiveRowsHtml = f'<tr><td colspan="6" style="padding: 10px; border: 1px solid #ddd; text-align: center; color: #555;">No se registran {pluralLower} con observacion en el DVR.</td></tr>'
    else:
        for item in zeroActiveRows:
            zeroActiveRowsHtml += f"""
        <tr>
            <td style="padding: 7px; border: 1px solid #ddd;">{item['ceco']}</td>
            <td style="padding: 7px; border: 1px solid #ddd;">{item['tienda']}</td>
            <td style="padding: 7px; border: 1px solid #ddd; text-align: center; color: #c00000; font-weight: bold;">{item['listado']}</td>
            <td style="padding: 7px; border: 1px solid #ddd; color: #c00000; font-weight: bold;">{item['tiempo']}</td>
            <td style="padding: 7px; border: 1px solid #ddd;">{item['estado']}</td>
            <td style="padding: 7px; border: 1px solid #ddd; font-size: 11px; color: #555;">{item['detalle']}</td>
        </tr>
        """

    return f"""
            <h4 class="{titleClass}">{segmentTitle} (Ultimas 48 horas)</h4>
            <div class="card-container">
                <div class="card">
                    <div class="card-title">CECOs Evaluados</div>
                    <div class="card-value">{metrics.get('cecosEvaluated', 0)}</div>
                    <div class="card-sub">{metrics.get('cecosWithReport48h', 0)} con reporte 48h</div>
                </div>
                <div class="card">
                    <div class="card-title">DVRs Unicos (48h)</div>
                    <div class="card-value">{metrics.get('uniqueDvrs48h', 0)}</div>
                    <div class="card-sub">{metrics.get('multiDvrCecos', 0)} CECO(s) con 2+ DVRs</div>
                </div>
                <div class="card">
                    <div class="card-title">Camaras Unicas (48h)</div>
                    <div class="card-value">{metrics.get('uniqueCameras48h', 0)}</div>
                </div>
                <div class="card">
                    <div class="card-title">Camaras con Falla Parcial (48h)</div>
                    <div class="card-value-critical">{metrics.get('failedCameras48h', 0)}</div>
                    <div class="card-sub">en {metrics.get('discrepancyCecos', 0)} {pluralLower} con DVR activo</div>
                </div>
                <div class="card">
                    <div class="card-title">{segmentTitle} con Observación en el DVR</div>
                    <div class="card-value-critical">{metrics.get('zeroActiveStores', 0)}</div>
                </div>
            </div>

            <h3 style="margin-top: 25px; margin-bottom: 5px;">{segmentTitle} con Observación en sus Camaras</h3>
            <p style="margin: 0 0 10px 0; font-size: 12px; color: #555;">Se muestran {partialCount} {pluralLower} con discrepancia frente al listado maestro y con total de camaras activas mayor a 0 en las ultimas 48 horas:</p>
            <table>
                <thead>
                    <tr>
                        <th style="background-color: #0D5C75;">CECO</th>
                        <th style="background-color: #0D5C75;">{singularLabel}</th>
                        <th style="background-color: #0D5C75;">Total de Camaras Activas</th>
                        <th style="background-color: #0D5C75;">Total de Camaras segun el Listado</th>
                        <th style="background-color: #0D5C75;">Camaras Inactivas</th>
                    </tr>
                </thead>
                <tbody>
                    {partialRowsHtml}
                </tbody>
            </table>

            <h3 style="margin-top: 25px; margin-bottom: 5px;">{segmentTitle} con Observación en el DVR</h3>
            <p style="margin: 0 0 10px 0; font-size: 12px; color: #555;">Se muestran {len(zeroActiveRows)} {pluralLower} que presentan alguna alerta en su DVR:</p>
            <table>
                <thead>
                    <tr>
                        <th style="background-color: #8B1E1E;">CECO</th>
                        <th style="background-color: #8B1E1E;">{singularLabel}</th>
                        <th style="background-color: #8B1E1E;">Camaras segun Listado</th>
                        <th style="background-color: #8B1E1E;">Tiempo sin Reporte</th>
                        <th style="background-color: #8B1E1E;">Estado Actual</th>
                        <th style="background-color: #8B1E1E;">Detalle</th>
                    </tr>
                </thead>
                <tbody>
                    {zeroActiveRowsHtml}
                </tbody>
            </table>
    """

def buildHtmlSummary(summaryDf, dailyComparisonDf, emailMetrics: dict, runTimestamp: str) -> str:
    tMetrics = emailMetrics.get("tiendas", {})
    aMetrics = emailMetrics.get("agentes", {})

    summaryLookup = {}
    if not summaryDf.empty:
        for _, sRow in summaryDf.iterrows():
            summaryLookup[str(sRow["ceco"]).strip()] = {
                "tiempo": str(sRow.get("tiempo sin grabacion", "sin dato")),
                "estado": str(sRow.get("estado actual", "OFFLINE / SIN REPORTE")),
                "detalle": str(sRow.get("detalle", "dvr sin comunicacion o sin grabacion activa"))
            }

    if dailyComparisonDf.empty:
        storesCompDf = dailyComparisonDf
        agentsCompDf = dailyComparisonDf
    else:
        isAgent = dailyComparisonDf["tienda"].astype(str).str.lower().str.contains("agente", na=False)
        storesCompDf = dailyComparisonDf[~isAgent]
        agentsCompDf = dailyComparisonDf[isAgent]

    storesSectionHtml = _buildSegmentSectionHtml(
        segmentTitle="Tiendas",
        singularLabel="Tienda",
        pluralLower="tienda(s)",
        titleClass="segment-title",
        metrics=tMetrics,
        segmentCompDf=storesCompDf,
        summaryLookup=summaryLookup
    )
    agentsSectionHtml = _buildSegmentSectionHtml(
        segmentTitle="Agentes",
        singularLabel="Agente",
        pluralLower="agente(s)",
        titleClass="segment-title-agents",
        metrics=aMetrics,
        segmentCompDf=agentsCompDf,
        summaryLookup=summaryLookup
    )
        
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: Arial, sans-serif; color: #333; line-height: 1.5; }}
            .container {{ max-width: 900px; margin: 0 auto; padding: 20px; }}
            .header {{ background-color: #1F4E79; color: white; padding: 15px 20px; border-radius: 6px 6px 0 0; }}
            .segment-title {{ margin: 18px 0 6px 0; font-size: 14px; color: #1F4E79; border-left: 4px solid #0D5C75; padding-left: 8px; }}
            .segment-title-agents {{ margin: 28px 0 6px 0; font-size: 14px; color: #1F4E79; border-left: 4px solid #1F4E79; padding-left: 8px; }}
            .card-container {{ display: flex; gap: 12px; margin: 10px 0 18px 0; }}
            .card {{ flex: 1; padding: 12px 10px; border-radius: 4px; background-color: #f8fafc; border: 1px solid #e2e8f0; text-align: center; }}
            .card-title {{ font-size: 11px; color: #64748b; text-transform: uppercase; font-weight: bold; }}
            .card-value {{ font-size: 22px; font-weight: bold; margin-top: 5px; color: #1e293b; }}
            .card-value-critical {{ font-size: 22px; font-weight: bold; margin-top: 5px; color: #b91c1c; }}
            .card-sub {{ font-size: 11px; color: #64748b; margin-top: 4px; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 15px; font-size: 12px; }}
            th {{ background-color: #1F4E79; color: white; padding: 8px; border: 1px solid #ddd; text-align: left; }}
            .footer {{ margin-top: 30px; font-size: 12px; color: #777; border-top: 1px solid #ddd; padding-top: 10px; }}
            .legend-box {{ background-color: #f1f5f9; padding: 12px; border-radius: 6px; margin-top: 15px; font-size: 12px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h2 style="margin: 0;">Reporte de Monitoreo CCTV - Grabaciones DVR</h2>
                <div style="font-size: 13px; opacity: 0.9; margin-top: 4px;">Fecha de ejecucion: {runTimestamp} | Resumen operativo: Ultimas 48 horas</div>
            </div>
            
            {storesSectionHtml}

            {agentsSectionHtml}

            <div class="legend-box">
                <b>Nota:</b> Los archivos Excel de Historico y Alertas adjuntos incluyen una pestana <b>"Leyenda de Estados"</b> con la definicion tecnica, criticidad y accion recomendada para cada valor de la columna 'Estado Actual'.
            </div>

            <p style="margin-top: 15px;">
                Se adjuntan los 3 reportes detallados en formato Excel:
                <ul>
                    <li><b>Historico del mes (-30 dias):</b> Pestanas con Resumen por DVR, Comparativo Canales (vs listado maestro de tracking), Camaras Observadas, Todas las Camaras y Leyenda Mensual.</li>
                    <li><b>Alertas del dia (D-1 a hoy):</b> Pestanas con Alertas por Camara, Resumen por DVR, Comparativo Canales (vs listado maestro de tracking) y Leyenda Alertas Diarias.</li>
                    <li><b>Resumen reporte historico:</b> Vista depurada de la hoja Comparativo Canales con tiendas que cuentan con discrepancia y total de camaras activas mayor a 0.</li>
                </ul>
            </p>

            <div class="footer">
                Sistema Automatizado de Control de Camaras CCTV - Servidor Interno.
            </div>
        </div>
    </body>
    </html>
    """
    return html

def executeMonitoringJob():
    now = datetime.now()
    runTimestamp = now.strftime("%Y-%m-%d %H:%M:%S")
    dateStamp = now.strftime("%Y%m%d_%H%M")
    
    print(f"[info] iniciando ciclo de monitoreo cctv - {runTimestamp}")
    
    try:
        # 1. extraer datos
        print("[info] consultando reporte mensual de camaras (30 dias)...")
        monthlyCameraDf, monthlySummaryDf, monthlyComparisonDf = MonthlyReportService.getMonthlyRecordingStatus(30)
        
        print("[info] consultando alertas urgentes de dvrs y detalle de camaras (ultimas 24-48h)...")
        cameraDf, summaryDf, dailyComparisonDf = DailyAlertService.getDailyAlerts(48)
        
        # 2. generar libros excel
        print("[info] generando archivos excel con pestana de comparativo de canales, resumen y detalle...")
        discrepancySummaryDf = ExcelExportService.filterHistoricalDiscrepancies(monthlyComparisonDf)
        monthlyExcelBytes = ExcelExportService.createMonthlyExcel(monthlyCameraDf, monthlySummaryDf, monthlyComparisonDf)
        dailyExcelBytes = ExcelExportService.createDailyAlertsExcel(cameraDf, summaryDf, dailyComparisonDf)
        summaryReportBytes = ExcelExportService.createHistoricalSummaryExcel(discrepancySummaryDf)
        
        monthlyFileName = f"reporte_historico_camaras_mes_{dateStamp}.xlsx"
        dailyFileName = f"reporte_alertas_dvr_dia_{dateStamp}.xlsx"
        summaryReportFileName = f"Resumen_reporte_historico_{dateStamp}.xlsx"
        
        # 3. construir cuerpo html (enfocado en ultimas 48h separado en tiendas y agentes con sus respectivas tablas)
        emailMetrics = DailyAlertService.getEmailMetrics48h(dailyComparisonDf, 48)
        htmlContent = buildHtmlSummary(summaryDf, dailyComparisonDf, emailMetrics, runTimestamp)
        
        # 4. enviar por correo mediante microsoft graph api
        recipients = [email.strip() for email in Config.EMAIL_RECEPTOR.split(",") if email.strip()]
        subject = f"Alerta y Reporte CCTV DVRs - {runTimestamp}"
        
        attachments = [
            (monthlyFileName, monthlyExcelBytes),
            (dailyFileName, dailyExcelBytes),
            (summaryReportFileName, summaryReportBytes)
        ]
        
        print(f"[info] enviando correo a: {recipients}...")
        sentOk = sendMailOffice365(
            sender=Config.EMAIL_EMISOR,
            subject=subject,
            messageBody=htmlContent,
            recipients=recipients,
            attachments=attachments
        )
        
        if sentOk:
            print("[ok] ciclo de monitoreo completado exitosamente")
        else:
            print("[error] no se pudo enviar el correo de monitoreo")
            
    except Exception as error:
        print(f"[error] error durante ejecucion del job de monitoreo: {str(error)}")

def main():
    # devCt: ejecucion inmediata si se pasa --run-once o ejecucion continua en servidor
    isRunOnce = "--run-once" in sys.argv
    
    if isRunOnce:
        executeMonitoringJob()
        return

    print("[info] servicio daemon de monitoreo cctv iniciado")
    executeMonitoringJob()
    
    while True:
        try:
            # devCt: calculo del tiempo restante hasta el inicio de la siguiente hora
            now = datetime.now()
            sleepSeconds = 3600 - (now.minute * 60 + now.second)
            print(f"[info] proxima ejecucion en {sleepSeconds} segundos ({round(sleepSeconds/60)} minutos)")
            time.sleep(sleepSeconds)
            executeMonitoringJob()
        except KeyboardInterrupt:
            print("[info] servicio daemon detenido por usuario")
            break
        except Exception as loopError:
            print(f"[error] error en ciclo principal: {str(loopError)}")
            time.sleep(60)

if __name__ == "__main__":
    main()
