import { chromium } from 'playwright'
const B = process.env.APP_BASE || 'http://127.0.0.1:8000'
const OUT = process.env.OUT_DIR || 'ui-shots'
const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] })
const ctx = await browser.newContext({ viewport: { width: 1500, height: 1000 } })
const page = await ctx.newPage()
const errs = []
page.on('pageerror', e => errs.push('PAGEERROR ' + e.message))
page.on('console', m => { if (m.type() === 'error') errs.push('CONSOLE ' + m.text()) })
const shot = async (n, full = true) => {
  const { mkdirSync } = await import('node:fs')
  mkdirSync(OUT, { recursive: true })
  await page.screenshot({ path: `${OUT}/${n}.png`, fullPage: full })
}
async function login(user, pass) {
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.evaluate(() => localStorage.clear())
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.fill('input[type=text]', user)
  await page.fill('input[type=password]', pass)
  await page.click('button[type=submit]')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(500)
}

// 1. planner: create req + plans
await login('planner', 'planner123')
await page.click('text=＋ 新建需求')
await page.click('text=填入题目例题')
await page.fill('input[placeholder="REQ-..."]', 'REQ-UI-EX-1')
await page.click('button:has-text("创建需求")')
await page.waitForURL('**/requirements/*', { timeout: 10000 })
await page.waitForTimeout(600)
await page.click('button:has-text("库存范围")')
await page.waitForTimeout(200)
for (const tag of ['Y-A-6000-01','Y-A-6000-02','Y-A-4000-01']) {
  await page.locator(`label:has-text("${tag}") input`).check()
}
await page.click('button:has-text("生成排料方案")')
await page.waitForTimeout(1600)
await page.click('button:has-text("批准此方案")')
await page.waitForTimeout(900)
await page.click('button:has-text("生成领料单")')
await page.waitForTimeout(900)
await shot('f1-planner')
// grab requirement id
const reqId = page.url().split('/').pop()

// 2. picker: scan + confirm
await login('picker', 'picker123')
await page.goto(B + '/picking', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await page.locator('.demo-user').first().click()
await page.waitForTimeout(500)
for (let i = 0; i < 4; i++) {
  const btn = page.locator('button:has-text("模拟扫")').first()
  if (await btn.count() === 0) break
  await btn.click()
  await page.waitForTimeout(400)
}
await shot('f2-picking-scanned')
await page.locator('button:has-text("确认领料并锁定原材")').click()
await page.waitForTimeout(1000)
await shot('f3-picking-confirmed')

// 3. cutter: start + cut all + close
await login('cutter', 'cutter123')
await page.goto(B + '/cutting', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('f4-cutting-ready')
await page.locator('button:has-text("开切")').first().click()
await page.waitForTimeout(1200)
await shot('f5-job-open')
// cut first two
for (let i = 0; i < 2; i++) {
  await page.locator('button:has-text("完成本刀报工")').click()
  await page.waitForTimeout(800)
}
await shot('f6-job-cut')
// try duplicate
await page.locator('button:has-text("用上一刀单号重复提交")').click()
await page.waitForTimeout(800)
await shot('f7-job-dup')
// close: currently the job already has all pieces cut, button is 结束并登记余料
await page.locator('button:has-text("结束并登记余料")').first().click()
await page.waitForTimeout(600)
await page.locator('.modal input[type=number]').fill('990')
await page.locator('button:has-text("确认结束")').click()
await page.waitForTimeout(1000)
await shot('f8-job-closed')

// 4. inspector remnant accept (990 below threshold)
await login('inspector', 'inspector123')
await page.goto(B + '/remnants', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('f9-remnants')
await page.locator('button:has-text("量测验收")').first().click()
await page.waitForTimeout(400)
await shot('f10-remnant-modal')
await page.locator('.modal input[type=number]').fill('990')
await page.locator('button:has-text("提交验收")').click()
await page.waitForTimeout(1000)
await shot('f11-remnant-done')

// 5. inventory + simulator
await login('planner', 'planner123')
await page.goto(B + '/inventory', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('f12-inventory')
await page.goto(B + '/simulator', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('f13-simulator')

console.log('reqId', reqId)
console.log('ERRS', JSON.stringify(errs, null, 1))
await browser.close()
