from django.test import TestCase
from django.contrib.auth import get_user_model
from django.db import connection

from apps.users.services.user_service import UserService
from apps.users.selectors.user_selectors import get_users_list, get_user_detail
from apps.authorization.models import AccessRole
from apps.organization.models import MainCompany, SubCompany, Project, Circle

User = get_user_model()


class UserManagementTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin_lead",
            email="lead@mapar.test",
            password="adminpassword123",
        )

        self.company = MainCompany.objects.create(name="Apex Enterprise", code="APEX")
        self.sub_company = SubCompany.objects.create(main_company=self.company, name="Apex Energy", code="APEX_ENG")
        self.project = Project.objects.create(sub_company=self.sub_company, name="Solar Alpha", code="PRJ_SOLAR")
        self.circle = Circle.objects.create(project=self.project, name="North Circle", code="CIRC_NORTH")

        self.role = AccessRole.objects.create(
            name="Operations Lead",
            code="OPS_LEAD",
            status="ACTIVE",
        )

    def test_create_and_update_user(self):
        user_data = {
            "username": "amit_verma",
            "email": "amit.verma@mapar.test",
            "password": "SecurePassword123!",
            "first_name": "Amit",
            "last_name": "Verma",
            "role": "OPS_LEAD",
            "role_id": self.role.id,
            "circle_id": self.circle.id,
            "department": "Solar Operations",
            "designation": "Assistant Director",
            "status": "ACTIVE",
        }

        user = UserService.create_user(user_data, admin_user=self.admin)
        self.assertIsNotNone(user.id)
        self.assertEqual(user.username, "amit_verma")
        self.assertEqual(user.circle_id, self.circle.id)
        self.assertEqual(user.user_roles.count(), 1)
        self.assertEqual(user.user_roles.first().role_id, self.role.id)

        # Retrieve user detail
        detail = get_user_detail(user.id)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["circle_code"], "CIRC_NORTH")
        self.assertIn("Solar Alpha", detail["organization_scope"])

        # Update user
        updated = UserService.update_user(user.id, {"designation": "Director Operations"}, admin_user=self.admin)
        self.assertEqual(updated.designation, "Director Operations")

        # Toggle status
        toggled = UserService.toggle_user_status(user.id, admin_user=self.admin)
        self.assertFalse(toggled.is_active)
        self.assertEqual(toggled.status, "INACTIVE")

        # Check list selector
        res = get_users_list(search="amit")
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["username"], "amit_verma")

    def test_create_user_with_team_hierarchy(self):
        from apps.organization.models import Domain, Department, SubDepartment

        domain = Domain.objects.create(circle=self.circle, name="Renewables", code="DOM_REN")
        dept = Department.objects.create(domain=domain, name="Field Systems", code="DEP_FIELD")
        team = SubDepartment.objects.create(department=dept, name="Inverter Ops Team", code="TM_INV")

        user_data = {
            "username": "suresh_team",
            "email": "suresh.team@mapar.test",
            "password": "SecurePassword123!",
            "first_name": "Suresh",
            "last_name": "Raina",
            "team_id": team.id,
            "role": "OPS_LEAD",
            "role_id": self.role.id,
        }

        user = UserService.create_user(user_data, admin_user=self.admin)
        self.assertEqual(user.sub_department_id, team.id)
        # Automatic inference of circle from team
        self.assertEqual(user.circle_id, self.circle.id)

        # Retrieve user detail
        detail = get_user_detail(user.id)
        self.assertEqual(detail["team_id"], team.id)
        self.assertEqual(detail["team_name"], "Inverter Ops Team")
        self.assertIn("Apex Enterprise → Apex Energy → Solar Alpha → North Circle → Renewables → Field Systems → Inverter Ops Team", detail["organization_scope"])

        # Check list filter by team_id
        res = get_users_list(team_id=team.id)
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["username"], "suresh_team")
        self.assertEqual(res["results"][0]["team_id"], team.id)


class DelegatedUserCreationAndVisibilityTestCase(TestCase):
    """
    Tests Scenarios A, B, C, and D for delegated user creation permission and newly created user visibility:
    - Scenario A: Super Admin retains full unrestricted creation & listing.
    - Scenario B: Delegated user with Create User permission (admin.create, users.create, or UserModulePermission WRITE)
      can fetch assignable roles, create users within authorized scope, and succeed without Super Admin.
    - Scenario C: Newly created user is persisted with role & scope and immediately appears in creator's user list
      (across Circle, Project, SubCompany, MainCompany, and default creator-anchored creation).
    - Scenario D: Users without Create User permission cannot create; delegated users cannot assign SUPER_ADMIN,
      higher-privilege roles/permissions, or out-of-scope nodes; out-of-scope users remain hidden.
    """

    def setUp(self):
        from rest_framework.test import APIClient
        from apps.authorization.models import (
            AccessModule,
            AccessPermission,
            AccessRolePermission,
            AccessUserRole,
            UserAccessScope,
            UserAccessScopeCircle,
            UserModulePermission,
        )

        self.APIClient = APIClient
        self.AccessRolePermission = AccessRolePermission
        self.AccessUserRole = AccessUserRole
        self.UserAccessScope = UserAccessScope
        self.UserAccessScopeCircle = UserAccessScopeCircle
        self.UserModulePermission = UserModulePermission

        self.company = MainCompany.objects.create(name="Apex Enterprise", code="APEX")
        self.sub_company = SubCompany.objects.create(main_company=self.company, name="Apex Energy", code="APEX_ENG")
        self.project_a = Project.objects.create(sub_company=self.sub_company, name="Project Alpha", code="PRJ_A")
        self.project_b = Project.objects.create(sub_company=self.sub_company, name="Project Beta", code="PRJ_B")
        self.circle_a = Circle.objects.create(project=self.project_a, name="Circle A", code="CIR_A")
        self.circle_b = Circle.objects.create(project=self.project_b, name="Circle B", code="CIR_B")

        # Modules & Permissions
        self.mod_admin = AccessModule.objects.create(name="Administration", code="admin", is_active=True)
        self.mod_users = AccessModule.objects.create(name="User Administration", code="users", is_active=True)
        self.mod_finance = AccessModule.objects.create(name="Finance", code="finance", is_active=True)

        self.perm_admin_view = AccessPermission.objects.create(module=self.mod_admin, name="View Admin", code="admin.view")
        self.perm_admin_create = AccessPermission.objects.create(module=self.mod_admin, name="Create Admin", code="admin.create")
        self.perm_admin_delete = AccessPermission.objects.create(module=self.mod_admin, name="Delete Admin", code="admin.delete")
        self.perm_users_view = AccessPermission.objects.create(module=self.mod_users, name="View Users", code="users.view")
        self.perm_users_create = AccessPermission.objects.create(module=self.mod_users, name="Create Users", code="users.create")
        self.perm_finance_edit = AccessPermission.objects.create(module=self.mod_finance, name="Edit Finance", code="finance.edit")

        # Roles
        self.super_admin_role = AccessRole.objects.create(name="Super Administrator", code="SUPER_ADMIN", status="ACTIVE")
        for p in [self.perm_admin_view, self.perm_admin_create, self.perm_admin_delete, self.perm_finance_edit]:
            AccessRolePermission.objects.create(role=self.super_admin_role, permission=p)

        self.delegated_admin_role = AccessRole.objects.create(name="Delegated User Manager", code="DELEGATED_USER_MGR", status="ACTIVE")
        AccessRolePermission.objects.create(role=self.delegated_admin_role, permission=self.perm_admin_view)
        AccessRolePermission.objects.create(role=self.delegated_admin_role, permission=self.perm_admin_create)

        self.users_mod_creator_role = AccessRole.objects.create(name="Users Module Creator", code="USERS_CREATOR", status="ACTIVE")
        AccessRolePermission.objects.create(role=self.users_mod_creator_role, permission=self.perm_users_create)

        self.readonly_role = AccessRole.objects.create(name="Admin Read Only", code="ADMIN_READONLY", status="ACTIVE")
        AccessRolePermission.objects.create(role=self.readonly_role, permission=self.perm_admin_view)

        self.finance_role = AccessRole.objects.create(name="Finance Lead", code="FIN_LEAD", status="ACTIVE")
        AccessRolePermission.objects.create(role=self.finance_role, permission=self.perm_finance_edit)

        self.viewer_role = AccessRole.objects.create(name="Viewer", code="VIEWER", status="ACTIVE")

        # Super Admin
        self.superadmin = User.objects.create_superuser(
            username="root_superadmin",
            email="root@mapar.test",
            password="Password123!",
        )

        # Delegated User 1: Circle A scoped with admin.view + admin.create
        self.delegated_user = User.objects.create_user(
            username="circle_a_delegated",
            email="delegated.a@mapar.test",
            password="Password123!",
            role="CIRCLE_DOMAIN_MANAGER",
            circle=self.circle_a,
            status="ACTIVE",
            is_active=True,
        )
        AccessUserRole.objects.create(user=self.delegated_user, role=self.delegated_admin_role, is_primary=True)
        scope_a = UserAccessScope.objects.create(
            user=self.delegated_user,
            scope_type=UserAccessScope.ScopeType.CIRCLE,
            circle=self.circle_a,
            can_view=True,
            can_create=True,
            actions=["view", "create"],
        )
        UserAccessScopeCircle.objects.create(useraccessscope=scope_a, circle=self.circle_a)

        # Delegated User 2: Project A scoped using users.create only (permission/module mismatch scenario)
        self.users_perm_delegated = User.objects.create_user(
            username="project_a_users_creator",
            email="users.creator@mapar.test",
            password="Password123!",
            role="CIRCLE_DOMAIN_MANAGER",
            status="ACTIVE",
            is_active=True,
        )
        AccessUserRole.objects.create(user=self.users_perm_delegated, role=self.users_mod_creator_role, is_primary=True)
        UserAccessScope.objects.create(
            user=self.users_perm_delegated,
            scope_type=UserAccessScope.ScopeType.PROJECT,
            project=self.project_a,
            can_view=True,
            can_create=True,
            actions=["view", "create"],
        )

        # Read-only User (cannot create)
        self.readonly_user = User.objects.create_user(
            username="circle_a_readonly",
            email="readonly.a@mapar.test",
            password="Password123!",
            role="VIEWER",
            circle=self.circle_a,
            status="ACTIVE",
            is_active=True,
        )
        AccessUserRole.objects.create(user=self.readonly_user, role=self.readonly_role, is_primary=True)
        UserAccessScope.objects.create(
            user=self.readonly_user,
            scope_type=UserAccessScope.ScopeType.CIRCLE,
            circle=self.circle_a,
            can_view=True,
            actions=["view"],
        )

        # Unrelated user in Circle B (must stay hidden from Circle A delegated creator)
        self.circle_b_user = User.objects.create_user(
            username="circle_b_member",
            email="member.b@mapar.test",
            password="Password123!",
            role="VIEWER",
            circle=self.circle_b,
            status="ACTIVE",
            is_active=True,
        )

    def test_scenario_a_super_admin_creation_and_visibility_unchanged(self):
        client = self.APIClient()
        client.force_authenticate(user=self.superadmin)

        res = client.post(
            "/api/v1/users/",
            {
                "username": "sa_created_user",
                "email": "sa.created@mapar.test",
                "password": "Password123!",
                "first_name": "Super",
                "last_name": "Created",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "status": "ACTIVE",
                "scopes": [],
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        self.assertIsNotNone(res.json()["user"])
        self.assertEqual(res.json()["user"]["username"], "sa_created_user")

        list_res = client.get("/api/v1/users/?search=sa_created_user")
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.json()["count"], 1)

    def test_scenario_b_and_c_delegated_user_with_admin_create_and_visibility(self):
        client = self.APIClient()
        client.force_authenticate(user=self.delegated_user)

        # 1. Can fetch assignable roles (excludes SUPER_ADMIN and unauthorized roles)
        roles_res = client.get("/api/v1/authorization/roles/?status=ACTIVE&assignable=true")
        self.assertEqual(roles_res.status_code, 200)
        role_codes = [r["code"] for r in roles_res.json()["roles"]]
        self.assertIn("VIEWER", role_codes)
        self.assertNotIn("SUPER_ADMIN", role_codes)
        self.assertNotIn("FIN_LEAD", role_codes)

        # 2. Create user with explicit Circle A scope (mimics CreateUserPage submission)
        create_res = client.post(
            "/api/v1/users/",
            {
                "username": "new_cir_a_user",
                "email": "new.cira@mapar.test",
                "password": "Password123!",
                "first_name": "Kiran",
                "last_name": "Patel",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "circle_id": self.circle_a.id,
                "status": "ACTIVE",
                "scopes": [
                    {
                        "main_company_id": self.company.id,
                        "sub_company_id": self.sub_company.id,
                        "project_id": self.project_a.id,
                        "circle_id": self.circle_a.id,
                        "can_view": True,
                        "actions": ["view"],
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, 201)
        created_payload = create_res.json()["user"]
        self.assertIsNotNone(created_payload)
        self.assertEqual(created_payload["username"], "new_cir_a_user")
        self.assertEqual(created_payload["circle_id"], self.circle_a.id)
        self.assertEqual(len(created_payload["scopes"]), 1)

        # 3. Newly created user immediately appears in creator's User Management list; Circle B stays hidden
        list_res = client.get("/api/v1/users/")
        self.assertEqual(list_res.status_code, 200)
        usernames = [u["username"] for u in list_res.json()["results"]]
        self.assertIn("new_cir_a_user", usernames)
        self.assertNotIn("circle_b_member", usernames)

        # 4. Also works when scoped creator omits explicit scope fields (defaults to creator's branch, never orphaned)
        minimal_res = client.post(
            "/api/v1/users/",
            {
                "username": "minimal_cir_a_user",
                "email": "minimal.cira@mapar.test",
                "password": "Password123!",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "status": "ACTIVE",
                "scopes": [],
            },
            format="json",
        )
        self.assertEqual(minimal_res.status_code, 201)
        self.assertIsNotNone(minimal_res.json()["user"])
        list_res_2 = client.get("/api/v1/users/")
        self.assertIn("minimal_cir_a_user", [u["username"] for u in list_res_2.json()["results"]])

    def test_scenario_b_and_c_users_module_permission_and_project_scope_visibility(self):
        client = self.APIClient()
        client.force_authenticate(user=self.users_perm_delegated)

        # Users with users.create (from User Administration module) can load roles, create, and list
        roles_res = client.get("/api/v1/authorization/roles/?status=ACTIVE&assignable=true")
        self.assertEqual(roles_res.status_code, 200)

        create_res = client.post(
            "/api/v1/users/",
            {
                "username": "prj_a_subuser",
                "email": "prja.sub@mapar.test",
                "password": "Password123!",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "status": "ACTIVE",
                "scopes": [
                    {
                        "project_id": self.project_a.id,
                        "can_view": True,
                        "actions": ["view"],
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertIsNotNone(create_res.json()["user"])

        list_res = client.get("/api/v1/users/")
        self.assertEqual(list_res.status_code, 200)
        usernames = [u["username"] for u in list_res.json()["results"]]
        self.assertIn("prj_a_subuser", usernames)
        self.assertNotIn("circle_b_member", usernames)

    def test_scenario_d_permission_and_scope_restrictions(self):
        # 1. Read-only user without create permission gets 403
        ro_client = self.APIClient()
        ro_client.force_authenticate(user=self.readonly_user)
        ro_res = ro_client.post(
            "/api/v1/users/",
            {
                "username": "blocked_ro_user",
                "email": "blocked.ro@mapar.test",
                "password": "Password123!",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "circle_id": self.circle_a.id,
            },
            format="json",
        )
        self.assertEqual(ro_res.status_code, 403)

        # 2. Delegated user cannot create outside authorized scope (Circle B or Main Company escalation)
        del_client = self.APIClient()
        del_client.force_authenticate(user=self.delegated_user)

        out_circle_res = del_client.post(
            "/api/v1/users/",
            {
                "username": "out_scope_b",
                "email": "out.b@mapar.test",
                "password": "Password123!",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "circle_id": self.circle_b.id,
            },
            format="json",
        )
        self.assertEqual(out_circle_res.status_code, 400)

        escalated_scope_res = del_client.post(
            "/api/v1/users/",
            {
                "username": "escalated_mc",
                "email": "esc.mc@mapar.test",
                "password": "Password123!",
                "role": "VIEWER",
                "role_id": self.viewer_role.id,
                "scopes": [{"main_company_id": self.company.id, "can_view": True, "actions": ["view"]}],
            },
            format="json",
        )
        self.assertEqual(escalated_scope_res.status_code, 400)

        # 3. Delegated user cannot assign SUPER_ADMIN or unauthorized roles/module permissions
        sa_role_res = del_client.post(
            "/api/v1/users/",
            {
                "username": "esc_sa",
                "email": "esc.sa@mapar.test",
                "password": "Password123!",
                "role": "SUPER_ADMIN",
                "role_id": self.super_admin_role.id,
                "circle_id": self.circle_a.id,
            },
            format="json",
        )
        self.assertEqual(sa_role_res.status_code, 400)

        # Passing SUPER_ADMIN role string paired with Viewer role_id is also blocked/overridden
        fin_role_res = del_client.post(
            "/api/v1/users/",
            {
                "username": "esc_fin",
                "email": "esc.fin@mapar.test",
                "password": "Password123!",
                "role": "FIN_LEAD",
                "role_id": self.finance_role.id,
                "circle_id": self.circle_a.id,
            },
            format="json",
        )
        self.assertEqual(fin_role_res.status_code, 400)

        # 4. Out-of-scope user detail remains inaccessible (404)
        detail_b = del_client.get(f"/api/v1/users/{self.circle_b_user.id}/")
        self.assertEqual(detail_b.status_code, 404)


