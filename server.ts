import express from 'express';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  COMMAND_CATALOG,
  VERSION,
  WizardState,
  advanceWizardStep,
  getBackupFilePath,
  runLmnCommand,
} from './src/lmnEngine.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

async function startServer() {
  const app = express();
  const port = Number(process.env.PORT) || 3000;

  app.use(express.json());

  app.get('/api/health', (_req, res) => {
    res.json({ ok: true, app: 'Lmn Tool', version: VERSION });
  });

  app.get('/api/commands', (_req, res) => {
    res.json({ version: VERSION, commands: COMMAND_CATALOG });
  });

  app.post('/api/run', async (req, res) => {
    const command = typeof req.body?.command === 'string' ? req.body.command : '';
    const rawCols = Number(req.body?.columns);
    const columns = Number.isFinite(rawCols) && rawCols >= 32 ? Math.min(200, Math.floor(rawCols)) : 80;
    const result = await runLmnCommand(command, columns);
    res.json(result);
  });

  app.post('/api/wizard', async (req, res) => {
    const wizard = req.body?.wizard as WizardState | undefined;
    const answer = typeof req.body?.answer === 'string' ? req.body.answer : '';
    if (!wizard || !wizard.step) {
      res.status(400).json({ error: 'Invalid wizard state' });
      return;
    }
    const result = await advanceWizardStep(wizard, answer);
    res.json(result);
  });

  app.get('/api/backups/:filename', (req, res) => {
    const filePath = getBackupFilePath(req.params.filename);
    if (!filePath) {
      res.status(404).json({ error: 'Backup file not found' });
      return;
    }
    res.download(filePath, req.params.filename);
  });

  if (process.env.NODE_ENV !== 'production') {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  app.listen(port, '0.0.0.0', () => {
    console.log(`Lmn Tool v${VERSION} server listening on http://0.0.0.0:${port}`);
  });
}

startServer().catch((err) => {
  console.error('Failed to start Lmn Tool server:', err);
  process.exit(1);
});
