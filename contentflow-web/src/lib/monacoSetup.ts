/**
 * Bundles the Monaco editor with the app instead of loading it from a CDN (the default of
 * @monaco-editor/react). Only the editor core, its editor features and the YAML language are
 * included; YAML highlighting needs no language worker, just the editor worker.
 */
import { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor/editor/editor.api";
import "monaco-editor/features/register.all";
import "monaco-editor/languages/definitions/yaml/register";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";

self.MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};

loader.config({ monaco: monaco as unknown as Parameters<typeof loader.config>[0]["monaco"] });

export { monaco };
