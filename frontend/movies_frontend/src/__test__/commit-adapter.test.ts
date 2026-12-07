/// <reference types="node" />
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import manifest from '../../package.json';

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../..');

interface PromptChoice {
  name?: string;
  value?: unknown;
}
interface PromptQuestion {
  name?: string;
  choices?: PromptChoice[];
}
type CommitAnswers = Record<string, string>;
type Prompter = (
  cz: { prompt: (questions: PromptQuestion[]) => Promise<CommitAnswers> },
  commit: (message: string) => void
) => unknown;
interface AdapterModule {
  prompter?: Prompter;
  default?: { prompter?: Prompter };
}

const configuredAdapterPath = (
  manifest as { config?: { commitizen?: { path?: string } } }
).config?.commitizen?.path;

function readJson(file: string): Record<string, unknown> {
  return JSON.parse(readFileSync(file, 'utf8')) as Record<string, unknown>;
}

// Adapters ship either CommonJS (require) or ESM-only (dynamic import).
async function loadAdapter(entry: string): Promise<AdapterModule> {
  try {
    return createRequire(import.meta.url)(entry) as AdapterModule;
  } catch (error) {
    if ((error as { code?: string }).code !== 'ERR_REQUIRE_ESM') throw error;
    return (await import(pathToFileURL(entry).href)) as AdapterModule;
  }
}

describe('commitizen adapter', () => {
  it('resolves the configured adapter to the maintained upstream package', () => {
    expect(typeof configuredAdapterPath).toBe('string');

    const adapterDir = resolve(frontendRoot, configuredAdapterPath ?? '');
    const adapterManifestPath = resolve(adapterDir, 'package.json');

    expect(existsSync(adapterManifestPath)).toBe(true);

    // The fork carried glob@7.2.3; only the upstream package may be wired in.
    expect(readJson(adapterManifestPath).name).toBe(
      'cz-conventional-changelog'
    );
  });

  it('exposes a prompter whose conventional type set covers feat, fix, docs, chore', async () => {
    const adapterDir = resolve(frontendRoot, configuredAdapterPath ?? '');
    const adapterManifest = readJson(resolve(adapterDir, 'package.json'));
    const entry = resolve(
      adapterDir,
      (adapterManifest.main as string) ?? 'index.js'
    );

    expect(existsSync(entry)).toBe(true);

    const adapter = await loadAdapter(entry);
    const prompter = adapter.prompter ?? adapter.default?.prompter;

    expect(typeof prompter).toBe('function');

    let asked: PromptQuestion[] = [];
    const answers: CommitAnswers = {
      type: 'feat',
      scope: '',
      subject: 'probe adapter contract',
      body: '',
      breaking: '',
      issues: '',
    };

    await prompter?.(
      {
        prompt: (questions) => {
          asked = questions;
          return Promise.resolve(answers);
        },
      },
      () => undefined
    );

    const typeQuestion = asked.find((question) => question.name === 'type');
    const typeValues = (typeQuestion?.choices ?? []).map(
      (choice) => choice.value
    );

    expect(typeValues).toEqual(
      expect.arrayContaining(['feat', 'fix', 'docs', 'chore'])
    );
  });
});
