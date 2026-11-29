import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

test("the completed case opens and exports with only the static preview", async ({ page, baseURL }) => {
  const unexpectedRequests: string[] = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.origin !== baseURL || !url.pathname.startsWith("/workspace/")) {
      unexpectedRequests.push(url.href);
    }
  });
  await page.goto("/workspace/?example=kauniainen");
  await expect(page.getByRole("heading", { name: "Tree canopy in Kauniainen" })).toBeVisible();
  await expect(page.getByText("Completed pilot · 2023 observations")).toBeVisible();
  const steps = page.getByRole("navigation", { name: "Assessment steps" });
  await steps.getByRole("button", { name: "Coverage and measurement" }).click();
  await expect(page.getByText("242.20 ha", { exact: true })).toBeVisible();
  await expect(page.getByText(">99.99%", { exact: true })).toBeVisible();
  await expect(page.getByText("Agrees within tolerance")).toBeVisible();
  await page.getByText("Calculation method and limits", { exact: true }).click();
  await expect(page.getByText(/Recorded coverage 99.999998%/)).toBeVisible();

  await steps.getByRole("button", { name: "Export", exact: true }).click();
  const brief = page.getByRole("region", { name: "Evidence brief" });
  await expect(brief.getByText(/40.37% of the classified area/)).toBeVisible();
  await expect(brief.getByText(/QGIS 3.44.16/)).toBeVisible();
  for (const [label, filename] of [
    ["Download canopy report", "canopy-assessment.md"],
    ["Download QGIS receipt (JSON)", "qgis-verification.json"],
  ]) {
    const event = page.waitForEvent("download");
    await page.getByRole("link", { name: label, exact: true }).click();
    const download = await event;
    const source = new URL("../../workspace/cases/kauniainen/" + filename, import.meta.url);
    expect(await readFile(await download.path())).toEqual(await readFile(source));
  }
  expect(unexpectedRequests).toEqual([]);
});
