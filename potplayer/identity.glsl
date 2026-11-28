//!HOOK MAIN
//!BIND HOOKED
//!DESC Frelio shader compatibility probe
vec4 hook() {
    return HOOKED_tex(HOOKED_pos);
}
