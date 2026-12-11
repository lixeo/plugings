// Browser work is limited to the local, reviewed test page selected by the caller.
export async function checkPage(url, smoke) {
  const task = await taskSpace(smoke ? "Gemini Task 本地浏览器连通验收" : "Gemini Task 区间网页产物验收");
  const page = task.page("p1");
  console.log("ORCA_SPACE " + task.spaceId);
  await page.goto(url);
  const results = [];
  if (smoke) {
    await page.waitForSelector("#check");
    await page.click("#check");
    const displayed = await page.evaluate(() => document.querySelector("#receipt").textContent);
    results.push({ name: "local-button", displayed, passed: displayed === "orca-native:ready" });
  } else {
    const cases = [
      ["empty", [], []],
      ["unsorted-overlap", [[8, 9], [2, 4], [1, 3]], [[1, 4], [8, 9]]],
      ["shared-endpoint", [[3, 7], [1, 3]], [[1, 7]]],
    ];
    await page.waitForSelector("#ranges");
    for (const [name, input, expected] of cases) {
      await page.fill("#ranges", JSON.stringify(input));
      await page.click("#merge");
      const displayed = await page.evaluate(() => document.querySelector("#result").textContent);
      let passed = false;
      try {
        passed = JSON.stringify(JSON.parse(displayed)) === JSON.stringify(expected);
      } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
      }
      results.push({ name, input, expected, displayed, passed });
    }
  }
  console.log("ORCA_RESULT " + JSON.stringify({ taskSpaceId: task.spaceId, page: page.label, results }));
}
