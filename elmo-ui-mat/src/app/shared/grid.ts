// Shared AG Grid setup: modules, compact Material theme (light / dark), HTML escaping for string cell renderers
import { AllCommunityModule, ModuleRegistry, colorSchemeDark, themeMaterial } from 'ag-grid-community';

ModuleRegistry.registerModules([AllCommunityModule]);

export function gridTheme(dark: boolean) {
  return (dark ? themeMaterial.withPart(colorSchemeDark) : themeMaterial).withParams({
    fontFamily: 'Roboto, sans-serif',
    fontSize: 12,
    headerFontSize: 12,
    spacing: 4,
    rowHeight: 30,
    headerHeight: 34,
  });
}

export function escapeHtml(value: unknown): string {
  return String(value ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
}
