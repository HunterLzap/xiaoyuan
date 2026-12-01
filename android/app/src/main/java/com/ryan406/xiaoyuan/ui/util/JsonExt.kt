package com.ryan406.xiaoyuan.ui.util

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** 从 JsonObject 按候选键取第一个非空字符串。 */
fun JsonObject.pickString(vararg keys: String): String? =
    keys.asSequence().mapNotNull { key ->
        when (val element = this[key]) {
            is JsonNull, null -> null
            is JsonPrimitive -> element.contentOrNull?.takeIf { it.isNotBlank() }
            else -> null
        }
    }.firstOrNull()

/** 从 JsonObject 按候选键取第一个可解析的 Long。 */
fun JsonObject.pickLong(vararg keys: String): Long? =
    keys.asSequence().mapNotNull { key ->
        (this[key] as? JsonPrimitive)?.contentOrNull?.toLongOrNull()
    }.firstOrNull()

/** 从 JsonObject 按候选键取第一个可解析的 Int。 */
fun JsonObject.pickInt(vararg keys: String): Int? =
    keys.asSequence().mapNotNull { key ->
        (this[key] as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
    }.firstOrNull()

/** 取某个键下的对象数组。 */
fun JsonObject.objects(key: String): List<JsonObject> =
    (this[key] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

/** 依次尝试多个候选键，返回第一个非空对象数组。 */
fun JsonObject.firstObjects(vararg keys: String): List<JsonObject> {
    for (key in keys) {
        val list = objects(key)
        if (list.isNotEmpty()) return list
    }
    return emptyList()
}

/** 读取嵌套布尔值（兼容 true/false 字符串）。 */
fun JsonObject.pickBool(vararg keys: String): Boolean? =
    keys.asSequence().mapNotNull { key ->
        when (val element = this[key]) {
            is JsonNull, null -> null
            is JsonPrimitive -> element.contentOrNull?.lowercase()?.let {
                when (it) {
                    "true", "1", "yes" -> true
                    "false", "0", "no" -> false
                    else -> null
                }
            }
            else -> null
        }
    }.firstOrNull()
