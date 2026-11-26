import { chromium } from 'playwright'
const B = process.env.APP_BASE || 'http://127.0.0.1:8000'
const OUT = process.env.OUT_DIR || 'ui-change-shots'
const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] })
const ctx = await browser.newContext({ viewport: { width: 1500, height: 1000 } })
const page = await ctx.newPage()
const errs = []
page.on('pageerror', (e) => errs.push('PAGEERROR ' + e.message))
page.on('console', (m) => { if (m.type() === 'error') errs.push('CONSOLE ' + m.text()) })
const shot = async (n) => {
  const { mkdirSync } = await import('node:fs')
  mkdirSync(OUT, { recursive: true })
  await page.screenshot({ path: `${OUT}/${n}.png`, fullPage: true })
}
async function login(user, pass) {
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.evaluate(() => localStorage.clear())
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.fill('input[type=text]', user)
  await page.fill('input[type=password]', pass)
  await page.click('button[type=submit]')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(400)
}

// 1. planner: open change order list and create an order against the seeded demo requirement
await login('planner', 'planner123')
await page.goto(B + '/change-orders', { waitUntil: 'networkidle' })
await page.waitForTimeout(600)
await page.click('button:has-text("新建改制单")')
await page.waitForTimeout(300)
// pick the seeded demo requirement (after a reset it is the only requirement)
const reqSelect = page.locator('select').first()
const optCount = await reqSelect.locator('option').count()
const demoLabel = await reqSelect.locator('option', { hasText: 'REQ-CHG-DEMO' }).first().textContent().catch(() => null)
await reqSelect.selectOption({ label: demoLabel?.trim() || (await reqSelect.locator('option').first().textContent()).trim() })
// fill two change lines X:3100->2500, Y:2600->3000
const rows = page.locator('table tbody tr')
await rows.first().locator('input').nth(0).fill('X')
await rows.first().locator('input[type=number]').nth(0).fill('3100')
await rows.first().locator('input[type=number]').nth(1).fill('2500')
await page.click('button:has-text("增加一行")')
const rows2 = page.locator('table tbody tr')
await rows2.nth(1).locator('input').nth(0).fill('Y')
await rows2.nth(1).locator('input[type=number]').nth(0).fill('2600')
await rows2.nth(1).locator('input[type=number]').nth(1).fill('3000')
await page.fill('input[placeholder="客户函-..."]', '客户函-UI-1')
await shot('c1-change-form')
await page.click('button:has-text("创建改制单")')
await page.waitForURL('**/change-orders/*', { timeout: 10000 })
await page.waitForTimeout(600)

// 2. preview: four lists for both strategies
await page.click('button:has-text("生成处置预览")')
await page.waitForTimeout(900)
await shot('c2-preview')
const bodyText = await page.locator('body').innerText()
if (!bodyText.includes('保留归属') || !bodyText.includes('重新匹配')) throw new Error('缺少两种策略')
if (!bodyText.includes('需补做') || !bodyText.includes('转余件')) throw new Error('缺少四类清单')

// 3. choose rematch and approve
await page.check('input[value="rematch"]')
await shot('c3-rematch-selected')
await page.click('button:has-text("批准改制单")')
await page.waitForTimeout(1000)
await shot('c4-approved-actions')
const afterApprove = await page.locator('body').innerText()
if (!afterApprove.includes('交付核验')) throw new Error('批准后缺少交付核验')

// grab the change order id
const orderId = page.url().split('/').pop()

// 4. cutter: execute the two rework actions
await login('cutter', 'cutter123')
await page.goto(B + '/change-execution', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('c5-execution')
const modifyCount = await page.locator('button:has-text("裁短报工")').count()
for (let i = 0; i < modifyCount; i++) {
  await page.locator('button:has-text("裁短报工")').first().click()
  await page.waitForTimeout(700)
}
await shot('c6-modified')
const execText = await page.locator('body').innerText()
if (!execText.includes('新标')) throw new Error('改制后未签发新标识')

// 5. planner: delivery check shows no missing positions and valid tags
await login('planner', 'planner123')
await page.goto(B + `/change-orders/${orderId}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('c7-delivery-check')
// 状态标签在无缺件时渲染为绿色「件位齐全」（卡片标题本身含“缺件”字样，故只认绿色状态标签）。
const complete = await page.locator('.card-head .tag').evaluateAll(
  (els) => els.some((e) => e.className.includes('green') && e.textContent.includes('件位齐全')),
)
if (!complete) throw new Error('交付核验未显示件位齐全标签')

console.log('modify buttons executed:', modifyCount)
console.log('ERRS', JSON.stringify(errs, null, 1))
await browser.close()
