import { expect, open, test } from "nsh/test";

test("renders the skanLLM native frontend with PDF selected", async () => {
  const app = await open("./App.tsx");
  expect(app.texts()).toContain("skanLLM");
  expect(app.texts()).toContain("PDF z warstwą OCR");
  expect(app.texts()).toContain("Uruchom OCR");
  expect(app.texts()).toContain("Wybierz plik lub folder i uruchom OCR.");
});

test("accepts an input path and document name", async () => {
  const app = await open("./App.tsx");
  await app.type("id:input-path", "/tmp/skan.pdf");
  await app.type("id:document-name", "gazeta");
  expect(app.value("id:input-path")).toBe("/tmp/skan.pdf");
  expect(app.value("id:document-name")).toBe("gazeta");
});
