import { AllCommunityModule, ModuleRegistry, themeQuartz } from "ag-grid-community";

ModuleRegistry.registerModules([AllCommunityModule]);

export const lightGrid = themeQuartz.withParams({
  fontFamily: "Inter, -apple-system, Segoe UI, sans-serif",
  backgroundColor: "#ffffff",
  foregroundColor: "#211922",
  headerBackgroundColor: "#f6f6f3",
  oddRowBackgroundColor: "#fbfbf9",
  borderColor: "#dadad3",
  accentColor: "#e60023",
  borderRadius: 16,
  headerFontWeight: 700,
  rowBorder: true,
  columnBorder: true,
});

export const darkGrid = themeQuartz.withParams({
  fontFamily: "Inter, -apple-system, Segoe UI, sans-serif",
  backgroundColor: "#1c1716",
  foregroundColor: "#ece7e2",
  headerBackgroundColor: "#26211f",
  oddRowBackgroundColor: "#191413",
  borderColor: "#383231",
  accentColor: "#ff4d6d",
  borderRadius: 16,
  headerFontWeight: 700,
  rowBorder: true,
  columnBorder: true,
});
