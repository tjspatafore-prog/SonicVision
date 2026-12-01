import { Link, useLocation } from "react-router-dom";
import { Disc3, KeyRound, Settings as SettingsIcon } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

export default function AppHeader() {
  const loc = useLocation();
  const { user } = useAuth();
  const onSettings = loc.pathname === "/settings" || loc.pathname === "/account";

  return (
    <header
      data-testid="app-header"
      className="sticky top-0 z-50 backdrop-blur-xl bg-black/70 border-b border-white/10"
    >
      <div className="max-w-[1400px] mx-auto px-6 md:px-10 h-16 flex items-center justify-between">
        <Link to="/" className="flex items-center gap-3" data-testid="nav-home-link">
          <div className="w-9 h-9 rounded-md bg-gradient-to-br from-amber-500 to-amber-700 flex items-center justify-center">
            <Disc3 className="w-5 h-5 text-black" strokeWidth={2.4} />
          </div>
          <div className="flex flex-col leading-tight">
            <span
              className="text-base font-medium tracking-tight"
              style={{ fontFamily: "Outfit" }}
            >
              SonicVision
            </span>
            <span className="label-tracking text-[10px]">AI Music Video Forge</span>
          </div>
        </Link>
        <nav className="flex items-center gap-5 sm:gap-6">
          <Link
            to="/"
            data-testid="nav-projects-link"
            className={`text-sm transition-colors ${
              loc.pathname === "/" ? "text-amber-500" : "text-zinc-400 hover:text-zinc-100"
            }`}
          >
            Projects
          </Link>
          <Link
            to="/settings"
            data-testid="nav-settings-link"
            className={`inline-flex items-center gap-1.5 text-sm transition-colors ${
              onSettings ? "text-amber-500" : "text-zinc-400 hover:text-zinc-100"
            }`}
          >
            {user ? (
              <>
                <span className="w-5 h-5 rounded-full bg-amber-500/20 border border-amber-500/50 text-amber-400 text-[11px] font-medium inline-flex items-center justify-center uppercase">
                  {(user.name || user.email || "U")[0]}
                </span>
                <span className="hidden sm:inline">Account &amp; Keys</span>
                <SettingsIcon className="w-3.5 h-3.5 sm:hidden" />
              </>
            ) : (
              <>
                <KeyRound className="w-3.5 h-3.5" />
                <span>Account &amp; Keys</span>
              </>
            )}
          </Link>
          <Link
            to="/new"
            data-testid="nav-new-link"
            className="text-sm px-4 py-2 rounded bg-amber-500 text-black font-medium hover:bg-amber-400 transition-colors"
          >
            New Project
          </Link>
        </nav>
      </div>
    </header>
  );
}
