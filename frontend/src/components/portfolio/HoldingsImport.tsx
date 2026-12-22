import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, type HoldingsPreview } from "@/lib/api";

const fieldClass = "w-full rounded-md border bg-background px-3 py-2 text-sm";
const EXAMPLE = "IKE; PKN.PL; 2,5; 80; PLN\nIKE; SAP.DE; 1";

/** Paste or load a holdings list, check it against current prices, then save it. */
export function HoldingsImport({ onImported }: { onImported: () => Promise<void> }) {
  const { t, i18n } = useTranslation();
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<HoldingsPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const number = (value: number, digits = 8) => value.toLocaleString(i18n.language, { maximumFractionDigits: digits });
  // Saving is only possible for exactly the text that was checked.
  const change = (value: string) => { setText(value); setPreview(null); setMessage(""); setError(""); };
  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setMessage(""); setError("");
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : t("portfolio.page.errorRefresh")); }
    finally { setBusy(false); }
  };
  const check = () => run(async () => setPreview((await api.previewHoldings(text)).preview));
  const save = () => run(async () => {
    await api.importHoldings(text);
    setText(""); setPreview(null);
    await onImported();
    setMessage(t("portfolio.holdingsImport.success"));
  });

  return <form className="space-y-3 rounded-lg border p-4" onSubmit={(event) => { event.preventDefault(); void check(); }}>
    <h3 className="font-medium">{t("portfolio.holdingsImport.title")}</h3>
    <p className="text-xs text-muted-foreground">{t("portfolio.holdingsImport.hint")}</p>
    <label className="block text-sm">{t("portfolio.holdingsImport.list")}<textarea required rows={6} dir="ltr" spellCheck={false} disabled={busy} value={text} placeholder={EXAMPLE} className={`${fieldClass} font-mono`} onChange={(event) => change(event.target.value)} /></label>
    <label className="block text-sm">{t("portfolio.holdingsImport.file")}<input disabled={busy} type="file" accept=".csv,.txt,text/csv,text/plain" className={fieldClass} onChange={(event) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (file) void run(async () => change(await file.text()));
    }} /></label>
    <button type="submit" disabled={busy || !text.trim()} className="rounded-md border px-3 py-2 text-sm disabled:opacity-50">{busy && !preview ? t("portfolio.holdingsImport.checking") : t("portfolio.holdingsImport.check")}</button>
    {preview && <>
      <div className="overflow-x-auto"><table className="w-full text-xs">
        <thead><tr className="text-start text-muted-foreground">{(["colBroker", "colSymbol", "colQuantity", "colCostPrice", "colValue"] as const).map((key) => <th key={key} className="p-1 text-start font-normal">{t(`portfolio.holdings.${key}`)}</th>)}</tr></thead>
        <tbody>{preview.rows.map((row) => <tr key={row.line} className="border-t align-top">
          <td className="p-1">{row.account}</td>
          <td className="p-1"><bdi className="font-medium">{row.symbol ?? row.input}</bdi>{row.error ? <p className="text-danger">{row.error}</p> : <p className="text-muted-foreground">{row.name}</p>}</td>
          <td className="p-1">{row.quantity == null ? "—" : number(row.quantity)}</td>
          <td className="p-1">{row.error || row.market_price == null ? "—" : <>{row.cost_price != null && `${number(row.cost_price)} / `}{number(row.market_price)} {row.currency}{row.price_as_of && <p className="text-muted-foreground">{new Date(row.price_as_of).toLocaleString(i18n.language)}</p>}</>}</td>
          <td className="p-1 whitespace-nowrap">{row.value == null ? "—" : `${number(row.value, 2)} ${preview.currency}`}</td>
        </tr>)}</tbody>
      </table></div>
      {preview.total == null
        ? <p role="alert" className="text-sm text-warning">{t("portfolio.holdingsImport.fix")}</p>
        : <p className="text-sm font-medium">{t("portfolio.holdingsImport.total", { value: `${number(preview.total, 2)} ${preview.currency}` })}</p>}
      <button type="button" onClick={() => void save()} disabled={busy || !preview.ready} className="rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50">{t("portfolio.holdingsImport.save")}</button>
    </>}
    {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </form>;
}
