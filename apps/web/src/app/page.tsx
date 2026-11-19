"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { UserMenu } from "../components/UserMenu";
import { 
  Film, 
  Plus, 
  Clock, 
  Sparkles, 
  Video, 
  Layers, 
  SlidersHorizontal,
  ChevronRight,
  RefreshCw,
  FolderOpen,
  Crown,
  LayoutTemplate,
  Palette,
  Globe2,
  CheckCircle2,
  Share2,
  Play
} from "lucide-react";
import { Project, Asset } from "../types/timeline";
import { 
  fetchProjects, 
  createProject, 
  fetchTemplates, 
  instantiateTemplate,
  fetchBrandProfiles,
  createBrandProfile,
  fetchExportPresets,
  fetchMediaLibrary,
  fetchSupportedLocales,
  fetchLocaleTranslations
} from "../lib/api";

export default function Dashboard() {
  const [activeTab, setActiveTab] = useState<"projects" | "templates" | "branding">("projects");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsError, setProjectsError] = useState(false);
  const [templates, setTemplates] = useState<any[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string>("all");
  const [brandProfiles, setBrandProfiles] = useState<any[]>([]);
  const [exportPresets, setExportPresets] = useState<any[]>([]);
  const [libraryAssets, setLibraryAssets] = useState<Asset[]>([]);
  const [locales, setLocales] = useState<any[]>([]);
  const [currentLocale, setCurrentLocale] = useState<string>("en");
  const [i18nStrings, setI18nStrings] = useState<Record<string, string>>({});
  
  const [isLoading, setIsLoading] = useState(true);
  const [showModal, setShowModal] = useState(false);
  const [showTemplateModal, setShowTemplateModal] = useState(false);
  const [activeTemplate, setActiveTemplate] = useState<any | null>(null);
  const [templateProjectTitle, setTemplateProjectTitle] = useState("");
  const [templateMediaMap, setTemplateMediaMap] = useState<Record<string, string>>({});
  const [templateBrandId, setTemplateBrandId] = useState<string>("");

  const [title, setTitle] = useState("");
  const [aspectRatio, setAspectRatio] = useState("16:9");
  const [description, setDescription] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  // New Brand Profile Form State
  const [newBrandName, setNewBrandName] = useState("");
  const [newPrimaryColor, setNewPrimaryColor] = useState("#008751");
  const [newAccentColor, setNewAccentColor] = useState("#FFD700");
  const [newFontFamily, setNewFontFamily] = useState("Montserrat");
  const [brandSaving, setBrandSaving] = useState(false);

  const loadAllData = async () => {
    setIsLoading(true);
    try {
      let projectsFailed = false;
      const [projData, tmplData, brandData, presetData, libData, locData] = await Promise.all([
        fetchProjects().catch(() => {
          projectsFailed = true; // an empty list would look like lost projects: remember that it failed
          return [];
        }),
        fetchTemplates().catch(() => []),
        fetchBrandProfiles().catch(() => []),
        fetchExportPresets().catch(() => []),
        fetchMediaLibrary().catch(() => []),
        fetchSupportedLocales().catch(() => [
          { code: "en", name: "English" },
          { code: "pcm", name: "Nigerian Pidgin" },
          { code: "yo", name: "Yorùbá" },
          { code: "ha", name: "Hausa" },
          { code: "ig", name: "Igbo" }
        ])
      ]);

      setProjects(projData);
      setProjectsError(projectsFailed);
      setTemplates(tmplData);
      setBrandProfiles(brandData);
      setExportPresets(presetData);
      setLibraryAssets(libData);
      setLocales(locData);

      // Load initial translations
      const trRes = await fetchLocaleTranslations("en").catch(() => ({ strings: {} }));
      setI18nStrings(trRes.strings || {});
    } catch (err) {
      console.error("Error loading dashboard data:", err);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadAllData();
  }, []);

  const handleLocaleChange = async (localeCode: string) => {
    setCurrentLocale(localeCode);
    try {
      const trRes = await fetchLocaleTranslations(localeCode);
      setI18nStrings(trRes.strings || {});
    } catch (err) {
      console.error("Locale switch error:", err);
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setIsSubmitting(true);
    try {
      await createProject({
        title,
        description,
        aspect_ratio: aspectRatio,
      });
      setShowModal(false);
      setTitle("");
      setDescription("");
      await loadAllData();
    } catch (err) {
      console.error("Create project failed:", err);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleOpenTemplateModal = (tmpl: any) => {
    setActiveTemplate(tmpl);
    setTemplateProjectTitle(`${tmpl.title} Project`);
    // Pre-populate slot map with ready assets if available
    const initialMap: Record<string, string> = {};
    const readyAssets = libraryAssets.filter((a) => a.status === "ready");
    if (tmpl.placeholders && readyAssets.length > 0) {
      tmpl.placeholders.forEach((p: any, idx: number) => {
        if (p.type === "video" || p.type === "image") {
          const matchedAsset = readyAssets[idx % readyAssets.length];
          if (matchedAsset) initialMap[p.id] = matchedAsset.id;
        }
      });
    }
    setTemplateMediaMap(initialMap);
    setShowTemplateModal(true);
  };

  const handleInstantiateTemplate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTemplate || !templateProjectTitle.trim()) return;
    setIsSubmitting(true);
    try {
      const res = await instantiateTemplate(activeTemplate.id, {
        project_title: templateProjectTitle,
        media_replacements: templateMediaMap,
        brand_profile_id: templateBrandId || undefined
      });
      setShowTemplateModal(false);
      await loadAllData();
      if (res.project_id) {
        window.location.href = `/editor/${res.project_id}`;
      }
    } catch (err: any) {
      alert(err.message || "Template instantiation failed");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCreateBrandProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newBrandName.trim()) return;
    setBrandSaving(true);
    try {
      await createBrandProfile({
        brand_name: newBrandName,
        primary_color: newPrimaryColor,
        secondary_color: "#FFFFFF",
        accent_color: newAccentColor,
        font_family: newFontFamily
      });
      setNewBrandName("");
      const updated = await fetchBrandProfiles();
      setBrandProfiles(updated);
    } catch (err: any) {
      alert(err.message || "Failed to create brand profile");
    } finally {
      setBrandSaving(false);
    }
  };

  const t = (key: string, fallback: string) => i18nStrings[key] || fallback;

  const filteredTemplates = selectedCategory === "all"
    ? templates
    : templates.filter((t) => t.category.toLowerCase() === selectedCategory.toLowerCase());

  return (
    <div className="min-h-screen bg-[#090a0f] text-slate-100 flex flex-col">
      {/* Top Navigation */}
      <header className="border-b border-slate-800/80 bg-[#0d0f17]/80 backdrop-blur-md sticky top-0 z-40 px-6 py-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-gradient-to-tr from-emerald-600 via-indigo-600 to-amber-500 p-0.5 flex items-center justify-center shadow-lg shadow-emerald-500/20">
            <div className="h-full w-full bg-[#0d0f17] rounded-[10px] flex items-center justify-center">
              <Film className="h-5 w-5 text-emerald-400" />
            </div>
          </div>
          <div>
            <h1 className="font-bold text-lg tracking-tight bg-gradient-to-r from-white via-slate-200 to-emerald-300 bg-clip-text text-transparent">
              {t("app_title", "OmniCut Studio")}
            </h1>
            <p className="text-xs text-slate-400 font-medium">
              {t("tagline", "AI-Powered Video Creation for African & Global Creators")}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {/* Language Switcher */}
          <div className="flex items-center gap-1.5 px-2.5 py-1.5 bg-[#121522] border border-slate-800 rounded-xl text-xs">
            <Globe2 className="h-3.5 w-3.5 text-emerald-400" />
            <select
              value={currentLocale}
              onChange={(e) => handleLocaleChange(e.target.value)}
              className="bg-transparent text-slate-300 focus:outline-none cursor-pointer text-xs"
            >
              {locales.map((loc) => (
                <option key={loc.code} value={loc.code} className="bg-slate-900 text-white">
                  {loc.native_name || loc.name}
                </option>
              ))}
            </select>
          </div>

          <button
            onClick={() => loadAllData()}
            className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/60 transition-colors"
            title="Refresh"
          >
            <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`} />
          </button>

          <Link
            href="/studio"
            className="flex items-center gap-1.5 px-3 py-2 border border-indigo-500/30 hover:border-indigo-400 bg-indigo-950/30 text-indigo-200 hover:text-white rounded-xl text-xs font-semibold transition-all shadow-sm"
          >
            <Sparkles className="h-4 w-4 text-indigo-400" />
            <span>AI Studio</span>
          </Link>

          <Link
            href="/library"
            className="flex items-center gap-1.5 px-3 py-2 border border-slate-800 hover:border-emerald-500/50 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <FolderOpen className="h-4 w-4 text-emerald-400" />
            <span>{t("nav_library", "Media Library")}</span>
          </Link>

          <Link
            href="/billing"
            className="flex items-center gap-1.5 px-3 py-2 border border-slate-800 hover:border-amber-500/50 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <Crown className="h-4 w-4 text-amber-400" />
            <span>{t("nav_billing", "Billing & Usage")}</span>
          </Link>
          
          <UserMenu />

          <button
            onClick={() => setShowModal(true)}
            className="flex items-center gap-2 px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl text-sm font-semibold shadow-lg shadow-emerald-600/25 transition-all hover:scale-[1.02] active:scale-[0.98]"
          >
            <Plus className="h-4 w-4" />
            <span>{t("btn_new_project", "New Project")}</span>
          </button>
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-6 py-8">
        {/* Banner Section */}
        <div className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-emerald-950/40 via-indigo-950/30 to-slate-900 border border-emerald-500/20 p-8 mb-8 shadow-2xl">
          <div className="max-w-2xl relative z-10">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs font-semibold mb-4">
              <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
              <span>Phase 12: African-Market Localization & Templates Ready</span>
            </div>
            <h2 className="text-3xl font-extrabold tracking-tight text-white mb-3">
              Tailored templates, brand kits, and fast social export presets.
            </h2>
            <p className="text-slate-300 text-sm leading-relaxed mb-6">
              Create ads for your boutique, owambe celebration reels, educational micro-lessons, and vertical hooks with automatic branding and local African typography.
            </p>
            <div className="flex items-center gap-3">
              <button
                onClick={() => setActiveTab("templates")}
                className="px-5 py-2.5 bg-emerald-500 text-slate-950 hover:bg-emerald-400 rounded-xl text-sm font-bold shadow-md transition-all hover:shadow-emerald-500/20"
              >
                Browse Creator Templates
              </button>
              <button
                onClick={() => setShowModal(true)}
                className="px-5 py-2.5 bg-slate-800 text-slate-200 hover:bg-slate-700 rounded-xl text-sm font-semibold transition-all"
              >
                Start Blank Project
              </button>
            </div>
          </div>
          <div className="absolute -right-10 -bottom-10 w-96 h-96 bg-emerald-600/10 rounded-full blur-3xl pointer-events-none" />
        </div>

        {/* Tab Navigation */}
        <div className="flex items-center gap-2 border-b border-slate-800/80 mb-6 pb-2">
          <button
            onClick={() => setActiveTab("projects")}
            className={`flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all ${
              activeTab === "projects"
                ? "bg-slate-800 text-white border border-slate-700"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-900"
            }`}
          >
            <Video className="h-4 w-4 text-emerald-400" />
            <span>{t("nav_projects", "Your Projects")} ({projects.length})</span>
          </button>

          <button
            onClick={() => setActiveTab("templates")}
            className={`flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all ${
              activeTab === "templates"
                ? "bg-slate-800 text-white border border-slate-700"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-900"
            }`}
          >
            <LayoutTemplate className="h-4 w-4 text-indigo-400" />
            <span>{t("nav_templates", "Templates Hub")} ({templates.length})</span>
          </button>

          <button
            onClick={() => setActiveTab("branding")}
            className={`flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all ${
              activeTab === "branding"
                ? "bg-slate-800 text-white border border-slate-700"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-900"
            }`}
          >
            <Palette className="h-4 w-4 text-amber-400" />
            <span>{t("nav_branding", "Brand Kit & Presets")}</span>
          </button>
        </div>

        {/* ── TAB 1: PROJECTS ────────────────────────────────────────────── */}
        {activeTab === "projects" && (
          <div>
            {isLoading && projects.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-24 text-slate-500 gap-3">
                <RefreshCw className="h-8 w-8 animate-spin text-emerald-500" />
                <p className="text-sm">Loading projects...</p>
              </div>
            ) : projectsError && projects.length === 0 ? (
              <div role="alert" className="border border-red-500/30 rounded-2xl p-12 text-center bg-red-950/20">
                <h4 className="text-base font-semibold text-white mb-1">We couldn&apos;t load your projects</h4>
                <p className="text-sm text-slate-400 max-w-sm mx-auto mb-6">
                  This is a connection problem, not lost work. Your projects are safe. Please try again.
                </p>
                <button
                  onClick={() => loadAllData()}
                  className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl text-sm font-semibold transition-all inline-flex items-center gap-2"
                >
                  <RefreshCw className="h-4 w-4" />
                  <span>Try again</span>
                </button>
              </div>
            ) : projects.length === 0 ? (
              <div className="border border-dashed border-slate-800 rounded-2xl p-12 text-center bg-slate-900/20">
                <Video className="h-12 w-12 text-slate-600 mx-auto mb-4" />
                <h4 className="text-base font-semibold text-white mb-1">No video projects yet</h4>
                <p className="text-sm text-slate-400 max-w-sm mx-auto mb-6">
                  Pick a template or start from scratch with non-destructive editing.
                </p>
                <button
                  onClick={() => setActiveTab("templates")}
                  className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl text-sm font-semibold transition-all inline-flex items-center gap-2"
                >
                  <LayoutTemplate className="h-4 w-4" />
                  <span>Explore Templates</span>
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                {projects.map((project) => (
                  <Link
                    key={project.id}
                    href={`/editor/${project.id}`}
                    className="group relative flex flex-col rounded-2xl bg-[#11131c] border border-slate-800/80 hover:border-emerald-500/50 hover:shadow-xl hover:shadow-emerald-500/5 transition-all overflow-hidden"
                  >
                    <div className="aspect-video bg-gradient-to-br from-slate-900 via-slate-950 to-emerald-950/30 relative flex items-center justify-center border-b border-slate-800/60 group-hover:brightness-110 transition-all">
                      <div className="h-12 w-12 rounded-full bg-slate-800/80 flex items-center justify-center text-slate-400 group-hover:bg-emerald-600 group-hover:text-white transition-all shadow-md">
                        <Film className="h-6 w-6" />
                      </div>
                      <div className="absolute top-3 left-3 px-2 py-1 bg-black/60 backdrop-blur-md rounded-md text-[10px] font-mono font-bold text-emerald-300 border border-white/10 uppercase">
                        {project.aspect_ratio || "16:9"}
                      </div>
                      <div className="absolute top-3 right-3 px-2 py-1 bg-black/60 backdrop-blur-md rounded-md text-[10px] font-mono text-slate-400 border border-white/10">
                        {project.target_width}x{project.target_height}
                      </div>
                    </div>

                    <div className="p-5 flex-1 flex flex-col justify-between">
                      <div>
                        <h4 className="font-bold text-white text-base group-hover:text-emerald-400 transition-colors line-clamp-1 mb-1.5">
                          {project.title}
                        </h4>
                        <p className="text-xs text-slate-400 line-clamp-2 leading-relaxed">
                          {project.description || "No description provided."}
                        </p>
                      </div>

                      <div className="mt-5 pt-4 border-t border-slate-800/60 flex items-center justify-between text-xs text-slate-500">
                        <span className="flex items-center gap-1.5">
                          <Clock className="h-3.5 w-3.5" />
                          <span>{new Date(project.updated_at || project.created_at).toLocaleDateString()}</span>
                        </span>
                        <span className="text-emerald-400 font-semibold group-hover:translate-x-1 transition-transform inline-flex items-center gap-1">
                          <span>Open Studio</span>
                          <ChevronRight className="h-3.5 w-3.5" />
                        </span>
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </div>
        )}

        {/* ── TAB 2: TEMPLATES HUB ────────────────────────────────────────── */}
        {activeTab === "templates" && (
          <div>
            {/* Category Filter Chips */}
            <div className="flex items-center gap-2 overflow-x-auto pb-3 mb-6 scrollbar-none">
              {[
                { id: "all", label: "All Categories" },
                { id: "small_business", label: "Small Business Ads" },
                { id: "product_promo", label: "Product Promos" },
                { id: "events", label: "Events & Owambe" },
                { id: "education", label: "Education & Lessons" },
                { id: "creator_intro", label: "Creator Intros" },
                { id: "testimonials", label: "Customer Reviews" },
                { id: "social_short", label: "Short-Form Social" }
              ].map((cat) => (
                <button
                  key={cat.id}
                  onClick={() => setSelectedCategory(cat.id)}
                  className={`px-3.5 py-1.5 rounded-full text-xs font-semibold whitespace-nowrap transition-all ${
                    selectedCategory === cat.id
                      ? "bg-emerald-500 text-slate-950 shadow-md shadow-emerald-500/20"
                      : "bg-[#121522] text-slate-400 hover:text-white border border-slate-800 hover:border-slate-700"
                  }`}
                >
                  {cat.label}
                </button>
              ))}
            </div>

            {/* Template Grid */}
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {filteredTemplates.map((tmpl) => (
                <div
                  key={tmpl.id}
                  className="flex flex-col rounded-2xl bg-[#11131c] border border-slate-800/80 hover:border-indigo-500/50 transition-all overflow-hidden"
                >
                  <div className="aspect-video bg-gradient-to-tr from-slate-900 via-indigo-950/40 to-slate-950 p-4 relative flex flex-col justify-between border-b border-slate-800/60">
                    <div className="flex items-center justify-between">
                      <span className="px-2 py-0.5 rounded bg-indigo-500/20 border border-indigo-500/30 text-[10px] font-bold text-indigo-300 uppercase">
                        {tmpl.recommended_aspect_ratio}
                      </span>
                      <span className="text-[10px] text-slate-400 font-mono bg-black/40 px-2 py-0.5 rounded">
                        {tmpl.recommended_duration_seconds}s
                      </span>
                    </div>

                    <div className="flex items-center justify-center py-4">
                      <LayoutTemplate className="h-10 w-10 text-indigo-400/80" />
                    </div>

                    <div className="flex flex-wrap gap-1">
                      {(tmpl.tags || []).slice(0, 3).map((tag: string) => (
                        <span key={tag} className="text-[9px] bg-slate-800 text-slate-400 px-1.5 py-0.5 rounded">
                          #{tag}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="p-5 flex-1 flex flex-col justify-between">
                    <div>
                      <h4 className="font-bold text-white text-base mb-1.5">{tmpl.title}</h4>
                      <p className="text-xs text-slate-400 line-clamp-2 leading-relaxed mb-4">
                        {tmpl.description}
                      </p>
                      
                      {/* Placeholders Summary */}
                      <div className="text-[11px] text-slate-500 space-y-1 mb-4 border-t border-slate-800/60 pt-3">
                        <div className="flex items-center justify-between">
                          <span>Media Slots:</span>
                          <span className="text-slate-300 font-medium">
                            {(tmpl.placeholders || []).filter((p: any) => p.type === "video" || p.type === "image").length} clips
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span>Text Slots:</span>
                          <span className="text-slate-300 font-medium">
                            {(tmpl.placeholders || []).filter((p: any) => p.type === "text").length} lines
                          </span>
                        </div>
                      </div>
                    </div>

                    <button
                      onClick={() => handleOpenTemplateModal(tmpl)}
                      className="w-full py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-xl text-xs font-bold transition-all shadow-md shadow-indigo-600/20 flex items-center justify-center gap-1.5"
                    >
                      <span>{t("btn_apply_template", "Use This Template")}</span>
                      <ChevronRight className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* ── TAB 3: BRAND KIT & PRESETS ──────────────────────────────────── */}
        {activeTab === "branding" && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
            {/* Left Column: Brand Profiles */}
            <div className="lg:col-span-2 space-y-6">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-lg font-bold text-white">Your Brand Profiles</h3>
                  <p className="text-xs text-slate-400">
                    Reusable colors, fonts, and identity applied across templates.
                  </p>
                </div>
              </div>

              {brandProfiles.length === 0 ? (
                <div className="border border-dashed border-slate-800 rounded-2xl p-8 text-center bg-slate-900/20 text-slate-500">
                  <Palette className="h-8 w-8 mx-auto mb-2 text-slate-600" />
                  <p className="text-sm">No brand profiles saved yet.</p>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {brandProfiles.map((b) => (
                    <div key={b.id} className="p-5 rounded-2xl bg-[#11131c] border border-slate-800">
                      <div className="flex items-center justify-between mb-3">
                        <h4 className="font-bold text-white text-sm">{b.brand_name}</h4>
                        <span className="text-[10px] bg-slate-800 text-slate-400 px-2 py-0.5 rounded font-mono">
                          {b.font_family}
                        </span>
                      </div>
                      <div className="flex items-center gap-3 mb-4">
                        <div className="flex items-center gap-1.5 text-xs text-slate-400">
                          <span className="h-4 w-4 rounded-full border border-white/20" style={{ backgroundColor: b.primary_color }} />
                          <span className="font-mono text-[10px]">{b.primary_color}</span>
                        </div>
                        <div className="flex items-center gap-1.5 text-xs text-slate-400">
                          <span className="h-4 w-4 rounded-full border border-white/20" style={{ backgroundColor: b.accent_color }} />
                          <span className="font-mono text-[10px]">{b.accent_color}</span>
                        </div>
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {b.intro_asset_id ? "✓ Intro Attached" : "• No Intro"} • {b.outro_asset_id ? "✓ Outro Attached" : "• No Outro"}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Add New Brand Profile Form */}
              <div className="p-6 rounded-2xl bg-[#11131c] border border-slate-800">
                <h4 className="text-sm font-bold text-white mb-4">Create Brand Profile</h4>
                <form onSubmit={handleCreateBrandProfile} className="space-y-4">
                  <div>
                    <label className="block text-xs font-semibold text-slate-300 mb-1">Brand / Creator Name</label>
                    <input
                      type="text"
                      required
                      value={newBrandName}
                      onChange={(e) => setNewBrandName(e.target.value)}
                      placeholder="e.g. Lagos Fashion House"
                      className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-white focus:outline-none focus:border-amber-500"
                    />
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-400 mb-1">Primary Color</label>
                      <input
                        type="color"
                        value={newPrimaryColor}
                        onChange={(e) => setNewPrimaryColor(e.target.value)}
                        className="w-full h-8 bg-transparent cursor-pointer rounded"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-400 mb-1">Accent Color</label>
                      <input
                        type="color"
                        value={newAccentColor}
                        onChange={(e) => setNewAccentColor(e.target.value)}
                        className="w-full h-8 bg-transparent cursor-pointer rounded"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-400 mb-1">Font Family</label>
                      <select
                        value={newFontFamily}
                        onChange={(e) => setNewFontFamily(e.target.value)}
                        className="w-full px-2 py-1.5 bg-slate-900 border border-slate-800 rounded-xl text-xs text-white"
                      >
                        <option value="Inter">Inter</option>
                        <option value="Montserrat">Montserrat</option>
                        <option value="Cabinet Grotesk">Cabinet Grotesk</option>
                        <option value="Playfair Display">Playfair Display</option>
                      </select>
                    </div>
                  </div>
                  <button
                    type="submit"
                    disabled={brandSaving || !newBrandName.trim()}
                    className="px-4 py-2 bg-amber-600 hover:bg-amber-500 disabled:opacity-50 text-white rounded-xl text-xs font-bold transition-all shadow-md"
                  >
                    {brandSaving ? "Saving..." : "Save Brand Profile"}
                  </button>
                </form>
              </div>
            </div>

            {/* Right Column: Social Export Presets */}
            <div className="space-y-4">
              <div>
                <h3 className="text-lg font-bold text-white">Social Export Presets</h3>
                <p className="text-xs text-slate-400">
                  Pre-configured resolutions for vertical, feed, and messaging channels.
                </p>
              </div>

              <div className="space-y-3">
                {exportPresets.map((preset) => (
                  <div key={preset.key} className="p-4 rounded-xl bg-[#11131c] border border-slate-800">
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-bold text-xs text-white">{preset.name}</span>
                      <span className="text-[10px] bg-slate-800 text-emerald-400 px-2 py-0.5 rounded font-mono font-bold">
                        {preset.aspect_ratio}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400 mb-2">{preset.description}</p>
                    <div className="text-[10px] text-slate-500 flex items-center justify-between">
                      <span>{preset.width}x{preset.height}</span>
                      <span>Max rec: {preset.max_recommended_duration_sec}s</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </main>

      {/* ── MODAL: INSTANTIATE TEMPLATE ──────────────────────────────────── */}
      {showTemplateModal && activeTemplate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="bg-[#11131c] border border-slate-800 rounded-2xl max-w-lg w-full p-6 shadow-2xl relative animate-in fade-in zoom-in-95 duration-150">
            <h3 className="text-lg font-bold text-white mb-1">Customize Template: {activeTemplate.title}</h3>
            <p className="text-xs text-slate-400 mb-5">
              Replace template placeholders with your own uploaded media and apply brand colors.
            </p>

            <form onSubmit={handleInstantiateTemplate} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">Project Title *</label>
                <input
                  type="text"
                  required
                  value={templateProjectTitle}
                  onChange={(e) => setTemplateProjectTitle(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-white focus:outline-none focus:border-indigo-500"
                />
              </div>

              {/* Media Slot Pickers */}
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-2">Assign Media Slots</label>
                {(activeTemplate.placeholders || [])
                  .filter((p: any) => p.type === "video" || p.type === "image")
                  .map((p: any) => (
                    <div key={p.id} className="mb-2 p-2.5 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center justify-between">
                      <div>
                        <div className="text-xs font-bold text-white">{p.name}</div>
                        <div className="text-[10px] text-slate-500">{p.description || `${p.recommended_duration}s suggested`}</div>
                      </div>
                      <select
                        value={templateMediaMap[p.id] || ""}
                        onChange={(e) => setTemplateMediaMap({ ...templateMediaMap, [p.id]: e.target.value })}
                        className="px-2 py-1 bg-slate-800 border border-slate-700 rounded text-xs text-slate-200"
                      >
                        <option value="">Keep as template placeholder (assign later in editor)</option>
                        {libraryAssets.filter((a) => a.status === "ready").map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.file_name} {a.duration_seconds ? `(${Math.round(a.duration_seconds)}s)` : "(Image)"}
                          </option>
                        ))}
                      </select>
                    </div>
                  ))}
              </div>

              {/* Optional Brand Profile */}
              {brandProfiles.length > 0 && (
                <div>
                  <label className="block text-xs font-semibold text-slate-300 mb-1">Apply Brand Kit (Optional)</label>
                  <select
                    value={templateBrandId}
                    onChange={(e) => setTemplateBrandId(e.target.value)}
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-white"
                  >
                    <option value="">No brand kit</option>
                    {brandProfiles.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.brand_name} ({b.font_family}, {b.primary_color})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-800/80">
                <button
                  type="button"
                  onClick={() => setShowTemplateModal(false)}
                  className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-white"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting || !templateProjectTitle.trim()}
                  className="px-5 py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-xl text-xs font-bold shadow-lg shadow-indigo-600/30"
                >
                  {isSubmitting ? "Building Project..." : "Create & Edit"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ── MODAL: NEW BLANK PROJECT ──────────────────────────────────────── */}
      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#11131c] border border-slate-800 rounded-2xl max-w-lg w-full p-6 shadow-2xl relative animate-in fade-in zoom-in-95 duration-150">
            <h3 className="text-xl font-bold text-white mb-2">Create New Video Project</h3>
            <p className="text-xs text-slate-400 mb-6">
              Configure canvas resolution and aspect ratio for your target platform.
            </p>

            <form onSubmit={handleCreateProject} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1.5">Project Title *</label>
                <input
                  type="text"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Lagos Comedy Skit Episode 4"
                  className="w-full px-3.5 py-2.5 bg-slate-900 border border-slate-800 rounded-xl text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1.5">Target Aspect Ratio</label>
                <div className="grid grid-cols-3 gap-2.5">
                  {[
                    { id: "16:9", label: "16:9 Landscape", sub: "YouTube / TV" },
                    { id: "9:16", label: "9:16 Vertical", sub: "TikTok / Reels" },
                    { id: "1:1", label: "1:1 Square", sub: "Instagram Post" },
                  ].map((ratio) => (
                    <button
                      type="button"
                      key={ratio.id}
                      onClick={() => setAspectRatio(ratio.id)}
                      className={`p-3 rounded-xl border text-left transition-all ${
                        aspectRatio === ratio.id
                          ? "bg-emerald-600/20 border-emerald-500 text-white"
                          : "bg-slate-900/60 border-slate-800 text-slate-400 hover:border-slate-700"
                      }`}
                    >
                      <div className="font-bold text-xs">{ratio.label}</div>
                      <div className="text-[10px] text-slate-500 mt-0.5">{ratio.sub}</div>
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1.5">Description (Optional)</label>
                <textarea
                  rows={2}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Notes, target audience, or script cues..."
                  className="w-full px-3.5 py-2 bg-slate-900 border border-slate-800 rounded-xl text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-800/80">
                <button
                  type="button"
                  onClick={() => setShowModal(false)}
                  className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-white"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting || !title.trim()}
                  className="px-5 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white rounded-xl text-xs font-bold shadow-lg shadow-emerald-600/30"
                >
                  {isSubmitting ? "Creating..." : "Create & Open Studio"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
