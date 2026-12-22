import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { HoldingsImport } from "../HoldingsImport";
import { api, type HoldingsPreview } from "@/lib/api";
import i18n from "@/i18n";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, api: { ...actual.api, previewHoldings: vi.fn(), importHoldings: vi.fn() } };
});
beforeEach(async () => { vi.clearAllMocks(); await i18n.changeLanguage("en"); });

const good = { line: 1, account: "IKE", input: "PKN.PL", symbol: "PKN.WA", quantity: 2.5, cost_price: null, error: null,
  name: "Orlen", currency: "PLN", market_price: 100, price_as_of: "2026-12-22T10:00:00Z", value: 250 };
const bad = { line: 2, account: "IKE", input: "NOPE.PL", symbol: "NOPE.WA", quantity: 1, cost_price: null, error: "Yahoo does not know NOPE.WA.", value: null };
const reply = (preview: HoldingsPreview) => ({ status: "ok", preview });
const list = () => screen.getByRole("textbox", { name: "Holdings list" });
const saveButton = () => screen.getByRole("button", { name: "Save holdings" });

async function check(text: string) {
  fireEvent.change(list(), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Check list" }));
  await screen.findByRole("button", { name: "Save holdings" });
}

it("shows recognised holdings and saves the checked list", async () => {
  vi.mocked(api.previewHoldings).mockResolvedValue(reply({ currency: "PLN", ready: true, total: 250, rows: [good] }));
  vi.mocked(api.importHoldings).mockResolvedValue({ status: "ok", imports: [] });
  const reload = vi.fn().mockResolvedValue(undefined);
  render(<HoldingsImport onImported={reload} />);
  await check("IKE;PKN.PL;2,5");
  expect(screen.getByText("Orlen")).toBeInTheDocument();
  expect(screen.getByText("Total: 250 PLN")).toBeInTheDocument();
  expect(api.importHoldings).not.toHaveBeenCalled();
  fireEvent.click(saveButton());
  await waitFor(() => expect(reload).toHaveBeenCalledOnce());
  expect(api.importHoldings).toHaveBeenCalledWith("IKE;PKN.PL;2,5");
  expect(screen.getByRole("status")).toHaveTextContent("Saved");
});

it("blocks saving while a holding is unresolved and never shows it as zero", async () => {
  vi.mocked(api.previewHoldings).mockResolvedValue(reply({ currency: "PLN", ready: false, total: null, rows: [good, bad] }));
  render(<HoldingsImport onImported={vi.fn()} />);
  await check("list");
  expect(screen.getByText("Yahoo does not know NOPE.WA.")).toBeInTheDocument();
  expect(screen.queryByText(/^0/)).not.toBeInTheDocument();
  expect(saveButton()).toBeDisabled();
});

it("requires a new check after the list changes", async () => {
  vi.mocked(api.previewHoldings).mockResolvedValue(reply({ currency: "PLN", ready: true, total: 250, rows: [good] }));
  render(<HoldingsImport onImported={vi.fn()} />);
  await check("IKE;PKN.PL;2,5");
  fireEvent.change(list(), { target: { value: "IKE;PKN.PL;9" } });
  expect(screen.queryByRole("button", { name: "Save holdings" })).not.toBeInTheDocument();
});

it("keeps the list when saving fails", async () => {
  vi.mocked(api.previewHoldings).mockResolvedValue(reply({ currency: "PLN", ready: true, total: 250, rows: [good] }));
  vi.mocked(api.importHoldings).mockRejectedValue(new Error("Select Paper or live accounts separately"));
  render(<HoldingsImport onImported={vi.fn()} />);
  await check("IKE;PKN.PL;2,5");
  fireEvent.click(saveButton());
  expect(await screen.findByRole("alert")).toHaveTextContent("Select Paper");
  expect(list()).toHaveValue("IKE;PKN.PL;2,5");
});
