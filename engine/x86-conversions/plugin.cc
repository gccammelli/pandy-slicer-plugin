/* GCC plugin for the arm64 engine: a floating-point number that does not fit the integer it is converted to gives what
 * the official x86-64 build gives (../README.md, "Phones"). C++ leaves that undefined; the processors disagree.
 *
 * Every scalar conversion becomes a range check around the same conversion, before any optimisation. The shapes are
 * those GCC compiles for x86-64 (SSE2): 8, 16 and 32 bit signed and 8 and 16 bit unsigned go through int32, uint32
 * through int64, uint64 through int64 in two halves; what does not fit gives int32's or int64's lowest value. A long
 * double is converted in the old floating-point unit: to 8 bits and to int16 it goes through int16. */
#define INCLUDE_STRING
#define INCLUDE_SET
#include "gcc-plugin.h"
#include "plugin-version.h"
#include "tree.h"
#include "gimple.h"
#include "tree-pass.h"
#include "context.h"
#include "gimple-iterator.h"
#include "gimplify.h"
#include "fold-const.h"
#include "real.h"
#include "builtins.h"
#include "output.h"
#include "diagnostic-core.h"
#include "stringpool.h"
#include "attribs.h"

int plugin_is_GPL_compatible;

namespace {
const pass_data data = {GIMPLE_PASS, "pandy_x86_conversions", OPTGROUP_NONE, TV_NONE, PROP_cfg, 0, 0, 0, 0};

/* What GCC's "round and convert" functions round with (it makes them of (int)floor(x) too), else CFN_LAST. */
combined_fn rounding(gimple *s) {
    if (!gimple_call_builtin_p(s, BUILT_IN_NORMAL)) return CFN_LAST;
    switch (DECL_FUNCTION_CODE(gimple_call_fndecl(s))) {
    CASE_FLT_FN(BUILT_IN_IFLOOR): CASE_FLT_FN(BUILT_IN_LFLOOR): CASE_FLT_FN(BUILT_IN_LLFLOOR): return CFN_BUILT_IN_FLOOR;
    CASE_FLT_FN(BUILT_IN_ICEIL): CASE_FLT_FN(BUILT_IN_LCEIL): CASE_FLT_FN(BUILT_IN_LLCEIL): return CFN_BUILT_IN_CEIL;
    CASE_FLT_FN(BUILT_IN_IROUND): CASE_FLT_FN(BUILT_IN_LROUND): CASE_FLT_FN(BUILT_IN_LLROUND): return CFN_BUILT_IN_ROUND;
    CASE_FLT_FN(BUILT_IN_IRINT): CASE_FLT_FN(BUILT_IN_LRINT): CASE_FLT_FN(BUILT_IN_LLRINT): return CFN_BUILT_IN_RINT;
    default: return CFN_LAST;
    }
}

/* Conversions written for ARM itself, which this plugin leaves alone: check.py asks for a reason. Each once, as
 * "name file". */
std::set<std::string> untouched;
void note_untouched(gimple *s) {
    std::string what;
    if (gasm *a = dyn_cast<gasm *>(s)) {
        if (strstr(gimple_asm_string(a), "fcvt") || strstr(gimple_asm_string(a), ".inst")) what = "asm";
    } else if (is_gimple_call(s) && gimple_call_fndecl(s) && DECL_NAME(gimple_call_fndecl(s))) {
        /* arm_neon.h: vcvtq_s32_f32, vcvtnq_s32_f32, vcvtd_s64_f64, ...: to an integer (_s or _u), from _f. */
        const char *n = IDENTIFIER_POINTER(DECL_NAME(gimple_call_fndecl(s))), *to = strchr(n, '_');
        if (!strncmp(n, "vcvt", 4) && to && (strstr(to, "_s") || strstr(to, "_u")) && strstr(to, "_f") && strstr(to, "_f") > to) {
            const char *integer = strstr(to, "_s") ? strstr(to, "_s") : strstr(to, "_u");
            if (integer < strstr(to, "_f")) what = n;
        }
    }
    if (!what.empty()) untouched.insert(what + " " + (LOCATION_FILE(gimple_location(s)) ? LOCATION_FILE(gimple_location(s)) : "?"));
}

/* 2^power, or -2^power, as a constant of the floating-point [type]. */
tree power_of_two(tree type, int power, bool negative) {
    REAL_VALUE_TYPE r;
    real_2expN(&r, power, TYPE_MODE(type));
    if (negative) r = real_value_negate(&r);
    return build_real(type, r);
}

/* The bits x86-64 converts to for such a function. __builtin_iround calls lround and keeps the low half, and so does
 * __builtin_irint, but where errno doesn't matter it is one 32-bit instruction. */
int rounded_to(combined_fn fn, gimple *s) {
    if (fn == CFN_BUILT_IN_ROUND || (fn == CFN_BUILT_IN_RINT && flag_errno_math)) return 64;
    return TYPE_PRECISION(TREE_TYPE(gimple_call_fntype(s)));
}

struct Rewriter {
    gimple_stmt_iterator *gsi;
    location_t loc;
    tree emit(tree type, tree_code code, tree a, tree b = NULL_TREE, tree c = NULL_TREE) {
        tree t = create_tmp_reg(type, "x86conv");
        gassign *g = c ? gimple_build_assign(t, code, a, b, c) : b ? gimple_build_assign(t, code, a, b) : gimple_build_assign(t, code, a);
        gimple_set_location(g, loc);
        gsi_insert_before(gsi, g, GSI_SAME_STMT);
        return t;
    }
    /* cvttsd2si and its relatives (fistp): [x] truncated to a signed integer of [bits], or its lowest value. */
    tree convert(tree x, int bits) {
        tree from = TREE_TYPE(x), to = bits == 16 ? intHI_type_node : bits == 32 ? intSI_type_node : intDI_type_node;
        /* Below: x > -2^31 - 1 where that is a number of the type (double), else x >= -2^31. A NaN fails either. */
        REAL_VALUE_TYPE low, one = dconst1;
        real_2expN(&low, bits - 1, TYPE_MODE(from));
        REAL_VALUE_TYPE next;
        real_arithmetic(&next, PLUS_EXPR, &low, &one);
        REAL_VALUE_TYPE rounded;
        bool exact = !real_convert_inexact(&rounded, from, &next);
        rounded = real_value_negate(&rounded);
        tree above = exact ? emit(boolean_type_node, GT_EXPR, x, build_real(from, rounded))
                           : emit(boolean_type_node, GE_EXPR, x, power_of_two(from, bits - 1, true));
        tree below = emit(boolean_type_node, LT_EXPR, x, power_of_two(from, bits - 1, false));
        tree fits = emit(boolean_type_node, BIT_AND_EXPR, above, below);
        /* Only a number that fits is converted: of any other, a later pass could assume that it never gets here. */
        tree value = emit(to, FIX_TRUNC_EXPR, emit(from, COND_EXPR, fits, x, build_zero_cst(from)));
        return emit(to, COND_EXPR, fits, value, TYPE_MIN_VALUE(to));
    }
    static bool real_convert_inexact(REAL_VALUE_TYPE *out, tree type, const REAL_VALUE_TYPE *in) {
        real_convert(out, TYPE_MODE(type), in);
        return !real_identical(out, in);
    }
};

/* The signed integer x86-64 converts to on the way to [to] (but uint64). A long double takes the old floating-point
 * unit, which has an instruction for 16 bits. */
int through(tree from, tree to) {
    int bits = TYPE_PRECISION(to);
    if (TYPE_PRECISION(from) > 64 && (bits <= 8 || (bits <= 16 && !TYPE_UNSIGNED(to)))) return 16;
    return bits > 32 || (bits == 32 && TYPE_UNSIGNED(to)) ? 64 : 32;
}

class Pass : public gimple_opt_pass {
public:
    explicit Pass(gcc::context *ctx) : gimple_opt_pass(data, ctx) {}
    unsigned int execute(function *fun) override {
        basic_block bb;
        FOR_EACH_BB_FN(bb, fun)
        for (gimple_stmt_iterator gsi = gsi_start_bb(bb); !gsi_end_p(gsi); gsi_next(&gsi)) {
            gimple *s = gsi_stmt(gsi);
            note_untouched(s);
            if (combined_fn fn = rounding(s); fn != CFN_LAST) {
                tree lhs = gimple_call_lhs(s), x = gimple_call_arg(s, 0), from = TREE_TYPE(x);
                tree decl = mathfn_built_in(from, as_builtin_fn(fn));
                if (!lhs || !decl) {
                    if (lhs) error_at(gimple_location(s), "pandy: a rounding that engine/x86-conversions does not handle");
                    continue;
                }
                Rewriter r{&gsi, gimple_location(s)};
                tree whole = create_tmp_reg(from, "x86conv");
                gcall *c = gimple_build_call(decl, 1, x);
                gimple_call_set_lhs(c, whole);
                gimple_set_location(c, gimple_location(s));
                gsi_insert_before(&gsi, c, GSI_SAME_STMT);
                tree value = r.convert(whole, rounded_to(fn, s));
                /* GCC 13 gives the call's value to a register first; a conversion straight into memory would not be valid. */
                gassign *g = is_gimple_reg(lhs) ? gimple_build_assign(lhs, NOP_EXPR, value)
                                                : gimple_build_assign(lhs, r.emit(TREE_TYPE(lhs), NOP_EXPR, value));
                gimple_set_location(g, gimple_location(s));
                gsi_replace(&gsi, g, true);
                continue;
            }
            if (!is_gimple_assign(s) || gimple_assign_rhs_code(s) != FIX_TRUNC_EXPR) continue;
            tree lhs = gimple_assign_lhs(s), to = TREE_TYPE(lhs), x = gimple_assign_rhs1(s), from = TREE_TYPE(x);
            if (TREE_CODE(from) != REAL_TYPE || !INTEGRAL_TYPE_P(to) || TYPE_PRECISION(to) > 64) {
                error_at(gimple_location(s), "pandy: a conversion from %qT to %qT that engine/x86-conversions does not handle", from, to);
                continue;
            }
            Rewriter r{&gsi, gimple_location(s)};
            tree value;
            if (TYPE_PRECISION(to) == 64 && TYPE_UNSIGNED(to)) {
                tree half = power_of_two(from, 63, false);
                tree big = r.emit(boolean_type_node, GE_EXPR, x, half);
                tree less = r.emit(from, MINUS_EXPR, x, half);
                tree part = r.convert(r.emit(from, COND_EXPR, big, less, x), 64);
                tree flipped = r.emit(intDI_type_node, BIT_XOR_EXPR, part, TYPE_MIN_VALUE(intDI_type_node));
                value = r.emit(intDI_type_node, COND_EXPR, big, flipped, part);
            } else
                value = r.convert(x, through(from, to));
            if (is_gimple_reg(lhs)) gimple_assign_set_rhs_with_ops(&gsi, NOP_EXPR, value);
            else gimple_assign_set_rhs_from_tree(&gsi, r.emit(to, NOP_EXPR, value));
        }
        return 0;
    }
};

/* Marks the object file with this plugin's version (a hash of this file, from build.sh), so that check.py can tell which
 * code of the finished engine went through here. The linker leaves the note out of the engine ("e"). */
void mark(void *, void *) {
    fprintf(asm_out_file, "\t.pushsection .note.pandy.x86conv,\"e\",%%progbits\n\t.string \"x86conv " PANDY_PLUGIN_ID "\"\n");
    for (const std::string &u : untouched) fprintf(asm_out_file, "\t.string \"untouched %s\"\n", u.c_str());
    fprintf(asm_out_file, "\t.popsection\n");
}
}

int plugin_init(plugin_name_args *info, plugin_gcc_version *version) {
    if (!plugin_default_version_check(version, &gcc_version)) {
        error("engine/x86-conversions was built for another GCC than this one");
        return 1;
    }
    static register_pass_info pass = {new Pass(g), "cfg", 1, PASS_POS_INSERT_AFTER};
    register_callback(info->base_name, PLUGIN_PASS_MANAGER_SETUP, NULL, &pass);
    register_callback(info->base_name, PLUGIN_FINISH_UNIT, mark, NULL);
    return 0;
}
