from typing import Tuple
import pandas as pd
from datetime import datetime, timedelta
from src.db import getDbConnection
from src.utils.dateUtils import compressDateList, getOperatingMinutesWithoutReport
from src.utils.trackingUtils import getTrackingChannelsMap

class MonthlyReportService:

    @staticmethod
    def getMonthlyRecordingStatus(daysBack: int = 30) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        now = datetime.now()
        # devCt: generacion de ventana movil exacta de ultimos n dias (d-30 a hoy)
        targetDates = [(now.date() - timedelta(days=i)) for i in range(daysBack - 1, -1, -1)]
        requiredMonths = sorted(list(set(d.strftime("%Y-%m") for d in targetDates)))

        # devCt: partir desde latest_status por (ceco, dvr_id, channel) para evitar colision en tiendas multi-dvr y conservar fallback para tiendas sin telemetria reciente
        query = """
        WITH latest_status AS (
            SELECT DISTINCT ON (store_ceco, dvr_id, channel)
                store_ceco,
                dvr_id,
                channel,
                camera_name,
                is_online,
                is_recording,
                captured_at_utc
            FROM sch_cctv.tbl_dvr_recording_status
            WHERE delete_at IS NULL
              AND captured_at_utc >= NOW() - INTERVAL '7 days'
            ORDER BY store_ceco, dvr_id, channel, captured_at_utc DESC
        ),
        active_cameras AS (
            SELECT
                ls.store_ceco,
                s.name AS store_name,
                ls.dvr_id::varchar AS dvr_id,
                ls.channel,
                COALESCE(ls.camera_name, cal.camera_name) AS camera_name,
                cal.year_month,
                cal.day_mask,
                COALESCE(ls.is_recording, false) AS is_recording,
                COALESCE(ls.is_online, false) AS is_online,
                ls.captured_at_utc
            FROM latest_status ls
            JOIN sch_cctv.tbl_store s ON s.ceco = ls.store_ceco AND s.status = 1 AND s.delete_at IS NULL
            LEFT JOIN sch_cctv.tbl_dvr_recording_calendar cal
                ON cal.store_ceco = ls.store_ceco
               AND cal.channel = ls.channel
               AND cal.year_month = ANY(%s)
            UNION ALL
            SELECT
                cal.store_ceco,
                s.name AS store_name,
                'CALENDAR_FALLBACK'::varchar AS dvr_id,
                cal.channel,
                cal.camera_name,
                cal.year_month,
                cal.day_mask,
                false AS is_recording,
                false AS is_online,
                NULL::timestamptz AS captured_at_utc
            FROM sch_cctv.tbl_dvr_recording_calendar cal
            JOIN sch_cctv.tbl_store s ON s.ceco = cal.store_ceco AND s.status = 1 AND s.delete_at IS NULL
            WHERE cal.year_month = ANY(%s)
              AND NOT EXISTS (
                  SELECT 1 FROM latest_status ls WHERE ls.store_ceco = cal.store_ceco
              )
        )
        SELECT
            store_ceco,
            store_name,
            dvr_id,
            channel,
            camera_name,
            year_month,
            day_mask,
            is_recording,
            is_online,
            captured_at_utc
        FROM active_cameras
        ORDER BY store_name, dvr_id, channel;
        """

        comparisonQuery = """
        SELECT 
            s.ceco,
            s.name AS store_name,
            COALESCE(d.reported_channels, 0) AS reported_channels,
            COALESCE(d.recording_channels, 0) AS recording_channels,
            d.last_report_at
        FROM sch_cctv.tbl_store s
        LEFT JOIN sch_cctv.fn_getstoredvrmonitoringsummary(%s) d ON d.store_ceco = s.ceco
        WHERE s.status = 1 AND s.delete_at IS NULL
        ORDER BY s.ceco;
        """

        with getDbConnection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(query, (requiredMonths, requiredMonths))
                rows = cursor.fetchall()

                cursor.execute(comparisonQuery, (48,))
                compDbRows = cursor.fetchall()

        # organizar mascaras por camara y mes
        cameraMap = {}
        for row in rows:
            storeCeco, storeName, dvrId, channel, cameraName, yearMonth, dayMask, isRecording, isOnline, capturedAt = row
            cameraKey = (storeCeco, dvrId, channel)
            
            if cameraKey not in cameraMap:
                cameraMap[cameraKey] = {
                    "ceco": storeCeco,
                    "tienda": storeName,
                    "canal": channel,
                    "camara": cameraName or f"Canal {channel}",
                    "masks": {},
                    "isRecording": isRecording,
                    "isOnline": isOnline,
                    "capturedAt": capturedAt
                }
            if yearMonth is not None:
                cameraMap[cameraKey]["masks"][yearMonth] = dayMask or ""

        processedRows = []
        for (storeCeco, dvrId, channel), data in cameraMap.items():
            missingDates = []
            
            # evaluar cada fecha dentro de la ventana de 30 dias
            for targetDate in targetDates:
                ym = targetDate.strftime("%Y-%m")
                dayIndex = targetDate.day - 1
                mask = data["masks"].get(ym, "")
                
                if dayIndex < len(mask):
                    if mask[dayIndex] == "0":
                        missingDates.append(targetDate)
                else:
                    missingDates.append(targetDate)

            accumulatedDays = len(missingDates)
            isRecording = data["isRecording"]
            isOnline = data["isOnline"]
            capturedAt = data["capturedAt"]
            opMinutes = getOperatingMinutesWithoutReport(capturedAt, now)

            # devCt: clasificar estado actual considerando ventana operativa (09:00 a 22:00) y umbral de 60 min
            if capturedAt is None or opMinutes is None or opMinutes > 60:
                if opMinutes is None or opMinutes > 780:
                    currentState = "OFFLINE / SIN REPORTE (>24H)"
                else:
                    currentState = "SIN REPORTE (>60 MIN)"
            elif isRecording is True:
                currentState = "GRABANDO"
            elif isRecording is False and isOnline is True:
                currentState = "ONLINE NO GRABA"
            elif isOnline is False:
                currentState = "OFFLINE"
            else:
                currentState = "SIN REPORTE (>60 MIN)"

            processedRows.append({
                "ceco": storeCeco,
                "tienda": data["tienda"],
                "canal": channel,
                "camara": data["camara"],
                "dias sin grabacion acumulado": accumulatedDays,
                "dias en los que dejo de grabar": compressDateList(missingDates),
                "estado actual": currentState
            })

        cameraDf = pd.DataFrame(processedRows)

        # devCt: generacion de hoja resumen historico agrupada por tienda/ceco
        storeSummaryList = []
        for ceco, group in cameraDf.groupby("ceco"):
            storeName = group["tienda"].iloc[0]
            totalCams = len(group)
            observedCams = group[(group["dias sin grabacion acumulado"] > 0) | (group["estado actual"] != "GRABANDO")]
            
            affectedChannels = ", ".join(str(ch) for ch in sorted(observedCams["canal"].unique().tolist())) if len(observedCams) > 0 else "Ninguno"
            maxDays = int(observedCams["dias sin grabacion acumulado"].max()) if len(observedCams) > 0 else 0
            
            states = set(group["estado actual"].unique())
            if states == {"GRABANDO"} and maxDays == 0:
                dvrState = "OPERATIVO"
                detailText = "todas las camaras grabando de forma continua sin perdidas"
            elif any("SIN REPORTE" in s or "OFFLINE" in s for s in states):
                dvrState = "CRITICO / OBSERVADO"
                detailText = f"{len(observedCams)} de {totalCams} camaras observadas. canales con falla: {affectedChannels}"
            else:
                dvrState = "HISTORICO OBSERVADO"
                detailText = f"{len(observedCams)} de {totalCams} camaras con hasta {maxDays} dias sin grabacion en los ultimos 30 dias"

            storeSummaryList.append({
                "ceco": ceco,
                "tienda": storeName,
                "total camaras": totalCams,
                "camaras observadas": len(observedCams),
                "canales observados": affectedChannels,
                "max dias sin grabacion": maxDays,
                "estado dvr": dvrState,
                "detalle": detailText
            })

        summaryDf = pd.DataFrame(storeSummaryList).sort_values(
            by=["max dias sin grabacion", "camaras observadas"], 
            ascending=[False, False]
        )

        # devCt: generacion de comparativo de canales con resumen real por tienda para evitar colision en tiendas multi-dvr
        trackingMap = getTrackingChannelsMap()
        comparisonList = []

        for storeCeco, storeName, reportedCh, recordingCh, lastReportAt in compDbRows:
            opMinutes = getOperatingMinutesWithoutReport(lastReportAt, now)

            # devCt: si el dvr no tiene reporte o supera 60 minutos en horario operativo sin reporte, sus camaras activas son 0
            if opMinutes is None or opMinutes > 60:
                activeCams = 0
            else:
                activeCams = recordingCh

            inactiveCams = max(0, reportedCh - activeCams)

            # devCt: calculo de discrepancias frente al tracking maestro (col f menos col d: listado menos camaras activas)
            if storeCeco in trackingMap:
                trackingVal = trackingMap[storeCeco]
                trackingDisplay = trackingVal
                diff = trackingVal - activeCams
                if diff == 0:
                    discrepancyText = "Sin discrepancias"
                else:
                    discrepancyText = f"Discrepancia ({diff})"
            else:
                trackingDisplay = "Sin informacion segun listado"
                discrepancyText = "Sin informacion segun listado"

            comparisonList.append({
                "ceco": storeCeco,
                "tienda": storeName,
                "total de puertos": reportedCh,
                "total de camaras activas": activeCams,
                "total de camaras inactivas": inactiveCams,
                "total de camaras segun el listado": trackingDisplay,
                "discrepancias": discrepancyText
            })

        comparisonDf = pd.DataFrame(comparisonList).sort_values("ceco")

        return cameraDf, summaryDf, comparisonDf
