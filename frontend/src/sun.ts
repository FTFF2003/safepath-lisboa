// Sunrise and sunset (v0.3): the "Almanac for Computers" algorithm (US Naval Observatory, 1990), official zenith
// 90.833° (refraction and the sun's radius); about 1–2 minutes of error at Lisbon's latitude.

const rad = Math.PI / 180;
const ZENITH = 90.833;

/** Calendar date (year, month 1-12, day) of an instant in a time zone. */
function dateIn(now: Date, timeZone: string): [number, number, number] {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
    .formatToParts(now);
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value);
  return [get("year"), get("month"), get("day")];
}

/** UTC instant of sunrise or sunset on a calendar date at (lat, lon); null if the sun does not rise / set. */
function sunEvent(y: number, m: number, d: number, lat: number, lon: number, rising: boolean): Date | null {
  const n = Math.floor((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 0)) / 86400000); // day of the year
  const lngHour = lon / 15;
  const t = n + ((rising ? 6 : 18) - lngHour) / 24;
  const M = 0.9856 * t - 3.289;
  let L = M + 1.916 * Math.sin(M * rad) + 0.02 * Math.sin(2 * M * rad) + 282.634;
  L = ((L % 360) + 360) % 360;
  let RA = Math.atan(0.91764 * Math.tan(L * rad)) / rad;
  RA = ((RA % 360) + 360) % 360;
  RA = (RA + Math.floor(L / 90) * 90 - Math.floor(RA / 90) * 90) / 15;
  const sinDec = 0.39782 * Math.sin(L * rad);
  const cosDec = Math.cos(Math.asin(sinDec));
  const cosH = (Math.cos(ZENITH * rad) - sinDec * Math.sin(lat * rad)) / (cosDec * Math.cos(lat * rad));
  if (cosH > 1 || cosH < -1) return null;
  const H = (rising ? 360 - Math.acos(cosH) / rad : Math.acos(cosH) / rad) / 15;
  const T = H + RA - 0.06571 * t - 6.622;
  const ut = (((T - lngHour) % 24) + 24) % 24;
  return new Date(Date.UTC(y, m - 1, d) + ut * 3600000);
}

export interface SunState { night: boolean; sunrise: Date | null; sunset: Date | null }

/** Night between sunset and sunrise of the current calendar date in `timeZone`, at (lat, lon). */
export function sunState(now: Date, lat: number, lon: number, timeZone = "Europe/Lisbon"): SunState {
  const [y, m, d] = dateIn(now, timeZone);
  const sunrise = sunEvent(y, m, d, lat, lon, true);
  const sunset = sunEvent(y, m, d, lat, lon, false);
  const night = !sunrise || !sunset ? false : now < sunrise || now >= sunset;
  return { night, sunrise, sunset };
}

export function clock(d: Date | null, timeZone = "Europe/Lisbon"): string {
  return d ? d.toLocaleTimeString("pt-PT", { timeZone, hour: "2-digit", minute: "2-digit" }) : "—";
}
