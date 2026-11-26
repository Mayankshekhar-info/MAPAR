import { AuthUser } from "../../features/auth/types/auth.types";
import { MAPAR_NAVIGATION_CONFIG } from "./navigation.config";
import { NavigationGroup, NavigationItem, UserRole } from "./navigation.types";

/**
 * Evaluates whether a user is authorized to access a navigation item or group.
 * Super Admin / Superuser has full platform access.
 * Non-admin access is checked dynamically against:
 * 1. user.permissions (e.g. "management.view", "slides.view", "uploads.view")
 * 2. user.accessible_modules (e.g. "management", "slides", "organization", "uploads")
 * 3. fallback to allowedRoles if permissions array is pending
 */
export function isItemAuthorized(
  user: AuthUser | null,
  requiredPermission?: string,
  moduleCode?: string,
  allowedRoles?: UserRole[],
  requiredAnyPermission?: string[],
  anyModuleCode?: string[]
): boolean {
  if (!user) return false;
  if (user.is_superuser || user.role === "SUPER_ADMIN") return true;

  // 1. Strict Module Code Check: If user has accessible_modules defined and item specifies module(s)
  const targetModules = anyModuleCode && anyModuleCode.length > 0 ? anyModuleCode : moduleCode ? [moduleCode] : [];
  if (targetModules.length > 0 && user.accessible_modules) {
    if (!targetModules.some((m) => user.accessible_modules?.includes(m))) {
      return false;
    }
  }

  // 2. Dynamic permission check
  const targetPerms =
    requiredAnyPermission && requiredAnyPermission.length > 0
      ? requiredAnyPermission
      : requiredPermission
      ? [requiredPermission]
      : [];

  if (targetPerms.length > 0 && user.permissions && user.permissions.length > 0) {
    if (targetPerms.some((p) => user.permissions?.includes(p)) || user.permissions.includes("*.*")) {
      return true;
    }
  }

  // 3. If module was granted in accessible_modules and no requiredPermission was specified, grant
  if (
    targetModules.length > 0 &&
    user.accessible_modules &&
    targetModules.some((m) => user.accessible_modules?.includes(m)) &&
    targetPerms.length === 0
  ) {
    return true;
  }

  // 4. If user permissions are loaded and this item requires a permission that is NOT granted, deny
  if (user.permissions && user.permissions.length > 0 && targetPerms.length > 0) {
    return false;
  }

  // 5. Fallback to allowedRoles if permissions not loaded
  if (!allowedRoles || allowedRoles.length === 0) return true;
  return allowedRoles.includes(user.role as UserRole);
}

/**
 * Resolves the visible navigation tree for the authenticated user based on dynamic authorization.
 */
export function resolveNavigation(user: AuthUser | null): NavigationGroup[] {
  const result: NavigationGroup[] = [];

  for (const group of MAPAR_NAVIGATION_CONFIG) {
    // Check group level authorization
    if (
      !isItemAuthorized(
        user,
        group.requiredPermission,
        group.moduleCode,
        group.allowedRoles,
        group.requiredAnyPermission,
        group.anyModuleCode
      )
    ) {
      continue;
    }

    const items: NavigationItem[] = [];

    for (const item of group.items) {
      if (
        !isItemAuthorized(
          user,
          item.requiredPermission,
          item.moduleCode,
          item.allowedRoles,
          item.requiredAnyPermission,
          item.anyModuleCode
        )
      ) {
        continue;
      }

      let filteredChildren: NavigationItem[] | undefined = undefined;
      if (item.children) {
        filteredChildren = item.children.filter((child) =>
          isItemAuthorized(
            user,
            child.requiredPermission,
            child.moduleCode,
            child.allowedRoles,
            child.requiredAnyPermission,
            child.anyModuleCode
          )
        );
      }

      items.push({
        ...item,
        children: filteredChildren,
      });
    }

    if (items.length > 0) {
      result.push({
        ...group,
        items,
      });
    }
  }

  return result;
}

/**
 * Finds the matching navigation item for a given pathname.
 */
export function findNavigationItem(pathname: string, groups: NavigationGroup[]): NavigationItem | null {
  for (const group of groups) {
    for (const item of group.items) {
      if (item.exact ? pathname === item.path : pathname.startsWith(item.path)) {
        if (item.children) {
          const matchedChild = item.children.find((c) => pathname === c.path || pathname.startsWith(c.path));
          if (matchedChild) return matchedChild;
        }
        return item;
      }
    }
  }
  return null;
}

/**
 * Computes breadcrumb items for a given pathname.
 */
export function resolveBreadcrumbs(
  pathname: string,
  groups: NavigationGroup[]
): { label: string; path: string }[] {
  if (pathname === "/") {
    return [{ label: "Management Cockpit", path: "/" }];
  }

  const breadcrumbs: { label: string; path: string }[] = [{ label: "Home", path: "/" }];

  for (const group of groups) {
    for (const item of group.items) {
      if (item.path !== "/" && pathname.startsWith(item.path)) {
        breadcrumbs.push({ label: item.label, path: item.path });
        if (item.children) {
          const child = item.children.find((c) => pathname === c.path);
          if (child) {
            breadcrumbs.push({ label: child.label, path: child.path });
          }
        }
        return breadcrumbs;
      }
    }
  }

  // Fallback for subpaths
  const segments = pathname.split("/").filter(Boolean);
  let currentPath = "";
  segments.forEach((seg) => {
    currentPath += `/${seg}`;
    breadcrumbs.push({
      label: seg.charAt(0).toUpperCase() + seg.slice(1).replace(/-/g, " "),
      path: currentPath,
    });
  });

  return breadcrumbs;
}

/**
 * Resolves a safe, authorized destination route for a user.
 * If the intended target route requires a module the user is not permitted to access,
 * this function adapts or redirects to the user's primary allowed workspace.
 */
export function resolveSafeLandingRoute(targetPath: string, user: AuthUser | null): string {
  if (!user) return "/login";
  if (user.is_superuser || user.role === "SUPER_ADMIN") return targetPath || "/";
  if (!user.accessible_modules || user.accessible_modules.length === 0) return targetPath || "/";

  // Task detail route rewrite across governance / audit / documents modules
  if (targetPath.startsWith("/governance/tasks/")) {
    const taskId = targetPath.split("/")[3];
    if (user.accessible_modules.includes("governance")) {
      return targetPath;
    }
    if (user.accessible_modules.includes("audit")) {
      return `/audit/tasks/${taskId}`;
    }
    if (user.accessible_modules.includes("documents")) {
      return `/documents/tasks/${taskId}`;
    }
  }

  if (targetPath.startsWith("/audit/tasks/")) {
    const taskId = targetPath.split("/")[3];
    if (user.accessible_modules.includes("audit")) {
      return targetPath;
    }
    if (user.accessible_modules.includes("documents")) {
      return `/documents/tasks/${taskId}`;
    }
    if (user.accessible_modules.includes("governance")) {
      return `/governance/tasks/${taskId}`;
    }
  }

  if (targetPath.startsWith("/documents/tasks/")) {
    const taskId = targetPath.split("/")[3];
    if (user.accessible_modules.includes("documents")) {
      return targetPath;
    }
    if (user.accessible_modules.includes("audit")) {
      return `/audit/tasks/${taskId}`;
    }
    if (user.accessible_modules.includes("governance")) {
      return `/governance/tasks/${taskId}`;
    }
  }

  // Find user's first allowed primary navigation item
  const firstAllowedItem = MAPAR_NAVIGATION_CONFIG
    .flatMap((g) => g.items)
    .find((item) => {
      const mods = item.anyModuleCode && item.anyModuleCode.length > 0 ? item.anyModuleCode : item.moduleCode ? [item.moduleCode] : [];
      return mods.some((m) => user.accessible_modules?.includes(m));
    });

  const fallbackPath = firstAllowedItem ? firstAllowedItem.path : "/";

  // If hitting root "/" cockpit but user lacks management module
  if (targetPath === "/" || !targetPath) {
    if (user.accessible_modules.includes("management")) {
      return "/";
    }
    return fallbackPath;
  }

  // Check required module for targetPath (including modules commented out from sidebar)
  const matchedItem = findNavigationItem(targetPath, MAPAR_NAVIGATION_CONFIG);
  const KNOWN_ROUTE_MODULES: Record<string, string> = {
    "/operations": "operations",
    "/workflow": "workflow",
    "/workforce": "workforce",
    "/finance": "finance",
    "/reporting": "reports",
    "/kpi": "kpi",
    "/governance": "governance",
    "/audit": "audit",
    "/documents": "documents",
    "/uploads": "uploads",
    "/slides": "slides",
    "/organization": "organization",
    "/users": "admin",
    "/admin": "admin",
  };
  const allowedModulesForItem =
    matchedItem?.anyModuleCode && matchedItem.anyModuleCode.length > 0
      ? matchedItem.anyModuleCode
      : matchedItem?.moduleCode
      ? [matchedItem.moduleCode]
      : KNOWN_ROUTE_MODULES[targetPath]
      ? [KNOWN_ROUTE_MODULES[targetPath]]
      : [];
  if (allowedModulesForItem.length > 0 && !allowedModulesForItem.some((m) => user.accessible_modules?.includes(m))) {
    return fallbackPath;
  }

  return targetPath;
}

