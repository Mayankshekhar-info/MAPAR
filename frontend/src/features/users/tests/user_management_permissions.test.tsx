import React from "react";
import "@testing-library/jest-dom/vitest";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { resolveNavigation } from "../../../app/navigation/navigation.resolver";
import { ProtectedRoute } from "../../auth/components/ProtectedRoute";
import { UserAccountsPage } from "../pages/UserAccountsPage";
import { CreateUserPage } from "../pages/CreateUserPage";
import { usersService } from "../api/usersService";
import { rolesService } from "../../roles/api/rolesService";
import { organizationService } from "../../organization/api/organizationService";

const mockAuthState: {
  user: any;
  isAuthenticated: boolean;
  isLoading: boolean;
  logout: () => void;
} = {
  user: null,
  isAuthenticated: true,
  isLoading: false,
  logout: vi.fn(),
};

vi.mock("../../auth", () => ({
  useAuth: () => mockAuthState,
  LoginPage: () => <div>Login Page</div>,
  ProtectedRoute: ({ children }: any) => <>{children}</>,
}));

vi.mock("../../auth/hooks/useAuth", () => ({
  useAuth: () => mockAuthState,
}));

function renderWithQuery(ui: React.ReactElement, initialEntries: any[] = ["/"]) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 0 },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={initialEntries}>{ui}</MemoryRouter>
    </QueryClientProvider>
  );
}

describe("User Management Delegated Permissions & Visibility", () => {
  const delegatedCreatorUser = {
    id: 10,
    username: "circle_a_mgr",
    email: "mgr.a@mapar.test",
    name: "Circle A Manager",
    role: "CIRCLE_DOMAIN_MANAGER",
    role_name: "Circle Manager",
    is_superuser: false,
    first_name: "Circle A",
    last_name: "Manager",
    accessible_modules: ["users"],
    permissions: ["users.create"],
    circle_id: 101,
    effective_circles: [101],
  };

  const readOnlyAdminUser = {
    id: 11,
    username: "circle_a_viewer",
    email: "viewer.a@mapar.test",
    name: "Circle A Viewer",
    role: "VIEWER",
    role_name: "Viewer",
    is_superuser: false,
    first_name: "Circle A",
    last_name: "Viewer",
    accessible_modules: ["admin"],
    permissions: ["admin.view"],
    circle_id: 101,
    effective_circles: [101],
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    mockAuthState.isAuthenticated = true;
    mockAuthState.isLoading = false;
  });

  afterEach(() => {
    cleanup();
  });

  it("allows delegated users with users.create permission to see User Accounts nav and access /users/create", () => {
    const groups = resolveNavigation(delegatedCreatorUser as any);
    const adminGroup = groups.find((g) => g.id === "administration");
    expect(adminGroup).toBeDefined();
    expect(adminGroup?.items.some((i) => i.id === "users")).toBe(true);

    mockAuthState.user = delegatedCreatorUser;
    renderWithQuery(
      <ProtectedRoute>
        <div>Create User Allowed</div>
      </ProtectedRoute>,
      ["/users/create"]
    );
    expect(screen.getByText("Create User Allowed")).toBeInTheDocument();
  });

  it("blocks read-only user without create permission from /users/create and hides Create User button", async () => {
    mockAuthState.user = readOnlyAdminUser;
    vi.spyOn(usersService, "getUsers").mockResolvedValue({
      success: true,
      count: 1,
      page: 1,
      page_size: 15,
      total_pages: 1,
      results: [
        {
          id: 11,
          username: "circle_a_viewer",
          email: "viewer.a@mapar.test",
          first_name: "Circle A",
          last_name: "Viewer",
          full_name: "Circle A Viewer",
          role: "VIEWER",
          role_name: "Viewer",
          status: "ACTIVE",
          is_active: true,
          circle_id: 101,
          circle_name: "Circle A",
          circle_code: "CIR_A",
          organization_scope: "Circle A",
          department: "",
          designation: "",
          date_joined: null,
          last_login: null,
        },
      ],
    });
    vi.spyOn(rolesService, "getRoles").mockResolvedValue([]);

    renderWithQuery(
      <ProtectedRoute>
        <div>Create Form</div>
      </ProtectedRoute>,
      ["/users/create"]
    );
    expect(screen.queryByText("Create Form")).not.toBeInTheDocument();
    expect(screen.getByText("Module Access Restricted")).toBeInTheDocument();

    renderWithQuery(<UserAccountsPage />, ["/users"]);
    await waitFor(() => {
      expect(screen.getByText("Circle A Viewer")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Create User/i })).not.toBeInTheDocument();
  });

  it("blocks non-superadmin user with zero accessible modules from bypassing ProtectedRoute", () => {
    mockAuthState.user = {
      ...readOnlyAdminUser,
      accessible_modules: [],
      permissions: [],
    };
    renderWithQuery(
      <ProtectedRoute>
        <div>Restricted Users Page</div>
      </ProtectedRoute>,
      ["/users"]
    );
    expect(screen.queryByText("Restricted Users Page")).not.toBeInTheDocument();
    expect(screen.getByText("Module Access Restricted")).toBeInTheDocument();
  });

  it("allows delegated creator to submit CreateUserPage with organization scope and see created user immediately", async () => {
    mockAuthState.user = delegatedCreatorUser;

    vi.spyOn(rolesService, "getRoles").mockResolvedValue([
      {
        id: 5,
        name: "Enterprise Viewer",
        code: "VIEWER",
        description: "Read-only access",
        role_type: "SYSTEM",
        risk_level: "LOW",
        status: "ACTIVE",
        permissions_count: 1,
        users_count: 1,
        created_at: null,
        updated_at: null,
      },
    ]);

    vi.spyOn(organizationService, "getOptions").mockResolvedValue([]);

    const createSpy = vi.spyOn(usersService, "createUser").mockResolvedValue({
      id: 99,
      username: "ramesh_cira",
      email: "ramesh.cira@mapar.test",
      first_name: "Ramesh",
      last_name: "Verma",
      full_name: "Ramesh Verma",
      role: "VIEWER",
      role_name: "Enterprise Viewer",
      status: "ACTIVE",
      is_active: true,
      circle_id: 101,
      circle_name: "Circle A",
      circle_code: "CIR_A",
      organization_scope: "Circle A",
      department: "",
      designation: "",
      date_joined: null,
      last_login: null,
      is_staff: false,
      is_superuser: false,
      phone: "",
      employee_id: null,
      roles: [],
    });

    const getUsersSpy = vi.spyOn(usersService, "getUsers").mockResolvedValue({
      success: true,
      count: 1,
      page: 1,
      page_size: 15,
      total_pages: 1,
      results: [
        {
          id: 99,
          username: "ramesh_cira",
          email: "ramesh.cira@mapar.test",
          first_name: "Ramesh",
          last_name: "Verma",
          full_name: "Ramesh Verma",
          role: "VIEWER",
          role_name: "Enterprise Viewer",
          status: "ACTIVE",
          is_active: true,
          circle_id: 101,
          circle_name: "Circle A",
          circle_code: "CIR_A",
          organization_scope: "Circle A",
          department: "",
          designation: "",
          date_joined: null,
          last_login: null,
        },
      ],
    });

    renderWithQuery(
      <Routes>
        <Route path="/users/create" element={<CreateUserPage />} />
        <Route path="/users" element={<UserAccountsPage />} />
      </Routes>,
      [
        {
          pathname: "/users/create",
          state: { initialHierarchy: { circle_id: 101 } },
        },
      ]
    );

    await waitFor(() => {
      expect(rolesService.getRoles).toHaveBeenCalledWith({ status: "ACTIVE", assignable: true });
    });

    // Scope pre-populated from initialHierarchy
    expect(screen.getByText(/3\. Organization Access Scope \(1\)/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Username/i), { target: { value: "ramesh_cira" } });
    fireEvent.change(screen.getByLabelText(/Email Address/i), { target: { value: "ramesh.cira@mapar.test" } });
    fireEvent.change(screen.getByLabelText(/^Password/i), { target: { value: "SecurePass123!" } });
    fireEvent.change(screen.getByLabelText(/Confirm Password/i), { target: { value: "SecurePass123!" } });

    // Select Enterprise Role
    fireEvent.mouseDown(screen.getByLabelText(/Assigned Enterprise Role/i));
    fireEvent.click(await screen.findByText("Enterprise Viewer"));

    const submitBtn = screen.getByRole("button", { name: /Create User Account/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledTimes(1);
    });

    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        username: "ramesh_cira",
        email: "ramesh.cira@mapar.test",
        role: "VIEWER",
        role_id: 5,
        circle_id: 101,
        scopes: expect.arrayContaining([expect.objectContaining({ circle_id: 101 })]),
      })
    );

    await waitFor(() => {
      expect(getUsersSpy).toHaveBeenCalled();
      expect(screen.getByText("Ramesh Verma")).toBeInTheDocument();
    });
  });
});
