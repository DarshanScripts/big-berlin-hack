import { defineConfig } from '@playwright/test'

export default defineConfig({
	testDir: './tests',
	testMatch: '**/*.spec.ts',
	workers: 1,
	use: {
		baseURL: 'http://127.0.0.1:4173',
		launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE },
	},
	webServer: {
		command: 'npm run dev -- --mode fixtures --host 127.0.0.1 --port 4173 --strictPort --bypass-lock',
		url: 'http://127.0.0.1:4173',
	},
})
