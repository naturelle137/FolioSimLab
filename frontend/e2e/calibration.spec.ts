import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { resolve } from 'node:path'

test('standalone calibration report fits desktop and mobile', async ({ browser }) => {
  const html = execFileSync('uv', ['run', 'python', '-c', `
from foliosimlab.research.calibration import calibration
from foliosimlab.research.report_html import render
rows = [{'date':'2024-01-01','instrument':str(i),'score':str(i),'return':str(i)} for i in range(10)]
r = calibration(rows)
r['model'] = {'id':'synthetic','version':1}
print(render(r))
`], { cwd: resolve(process.cwd(), '../backend'), encoding: 'utf8' })
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 900 } })
    await page.setContent(html)
    await expect(page.getByRole('heading', { name: 'Kalibrierungsbericht' })).toBeVisible()
    const fits = await page.locator('h1,h2,table,dl').evaluateAll((elements) =>
      elements.every((element) => {
        const box = element.getBoundingClientRect()
        return box.width > 0 && box.left >= 0 && box.right <= innerWidth
      }),
    )
    expect(fits).toBe(true)
    const sections = await page.locator('section').evaluateAll((elements) =>
      elements.map((element) => ({ top: element.getBoundingClientRect().top, bottom: element.getBoundingClientRect().bottom })),
    )
    expect(sections.every((section, i) => i === 0 || section.top >= sections[i - 1]!.bottom)).toBe(true)
    await page.close()
  }
})
