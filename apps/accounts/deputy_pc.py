from apps.accounts.role_resolution import user_effective_role_in

DEPUTY_PC_ROLE_KEY = "DEPUTY_PC"


def user_is_deputy_pc(user) -> bool:
    return user_effective_role_in(user, DEPUTY_PC_ROLE_KEY)
