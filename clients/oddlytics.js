// Small helper for the React app. Keep the key out of public code in production:
// call the API from your own backend or a serverless function, not straight from the browser.
const BASE_URL = import.meta.env?.VITE_ODDLYTICS_URL ?? "http://localhost:8000";
const API_KEY = import.meta.env?.VITE_ODDLYTICS_KEY;

async function call(path, params = {}) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null));
  const res = await fetch(`${BASE_URL}${path}${qs.size ? `?${qs}` : ""}`, {
    headers: { "X-API-Key": API_KEY },
  });
  if (!res.ok) throw new Error(`Oddlytics API ${res.status}: ${await res.text()}`);
  return res.json();
}

export const getCompetitions = () => call("/v1/competitions");
export const getPredictions = ({ competition, dateFrom, dateTo } = {}) =>
  call("/v1/predictions", { competition, date_from: dateFrom, date_to: dateTo });
export const getPrediction = (matchId) => call(`/v1/predictions/${matchId}`);
export const getResults = ({ competition, days } = {}) => call("/v1/results", { competition, days });
