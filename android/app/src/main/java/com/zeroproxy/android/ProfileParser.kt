package com.zeroproxy.android

import org.json.JSONArray
import org.json.JSONObject

/** 从面板下发的 sing-box JSON 提取节点，并保留选择组的默认出口。 */
data class NodeInfo(val tag: String, val type: String)
data class ParsedProfile(
    val config: String,
    val selectorTag: String,
    val selectedTag: String,
    val nodes: List<NodeInfo>,
)

object ProfileParser {
    private val nonNodeTypes = setOf("direct", "block", "selector", "urltest")

    fun parse(raw: String): ParsedProfile {
        val root = JSONObject(raw)
        val outbounds = root.optJSONArray("outbounds")
            ?: throw IllegalArgumentException("sing-box 配置缺少 outbounds")
        val byTag = outboundsByTag(outbounds)
        val selector = findMainSelector(outbounds, byTag)
            ?: throw IllegalArgumentException("sing-box 配置缺少节点选择组")
        val selectorTag = selector.optString("tag").trim()
        require(selectorTag.isNotEmpty()) { "sing-box 节点选择组缺少 tag" }
        val members = selector.optJSONArray("outbounds")
            ?: throw IllegalArgumentException("sing-box 节点选择组缺少 outbounds")
        require(members.length() > 0) { "sing-box 节点选择组为空" }
        val nodes = mutableListOf<NodeInfo>()
        for (index in 0 until members.length()) {
            val tag = members.optString(index).trim()
            val outbound = byTag[tag] ?: continue
            val type = outbound.optString("type")
            if (tag.isNotEmpty() && type.isNotEmpty() && type !in nonNodeTypes) {
                nodes += NodeInfo(tag, type)
            }
        }
        var selected = selector.optString("default").trim()
        if (selected.isBlank()) selected = members.optString(0).trim()
        require(selected.isNotEmpty()) { "sing-box 节点选择组缺少默认节点" }
        require((0 until members.length()).any { members.optString(it).trim() == selected }) {
            "sing-box 默认节点不在选择组中"
        }
        return ParsedProfile(raw, selectorTag, selected, nodes)
    }

    fun select(raw: String, tag: String): String {
        val root = JSONObject(raw)
        val outbounds = root.optJSONArray("outbounds")
            ?: throw IllegalArgumentException("sing-box 配置缺少 outbounds")
        val selector = findMainSelector(outbounds, outboundsByTag(outbounds))
            ?: throw IllegalArgumentException("sing-box 配置缺少节点选择组")
        val members = selector.optJSONArray("outbounds") ?: JSONArray()
        val tags = (0 until members.length()).map { members.optString(it) }
        require(tag in tags) { "节点 $tag 不在选择组中" }
        selector.put("default", tag)
        return root.toString()
    }

    private fun outboundsByTag(outbounds: JSONArray): Map<String, JSONObject> {
        val result = mutableMapOf<String, JSONObject>()
        for (index in 0 until outbounds.length()) {
            val outbound = outbounds.optJSONObject(index) ?: continue
            val tag = outbound.optString("tag").trim()
            if (tag.isNotEmpty()) {
                require(!result.containsKey(tag)) { "sing-box 配置出现重复 tag: $tag" }
                result[tag] = outbound
            }
        }
        return result
    }

    private fun findMainSelector(outbounds: JSONArray, byTag: Map<String, JSONObject>): JSONObject? {
        val selectors = (0 until outbounds.length())
            .map { outbounds.optJSONObject(it) }
            .filterNotNull()
            .filter { it.optString("type") == "selector" }
        return selectors.firstOrNull { it.optString("tag") == "🚀 节点选择" }
            ?: selectors.firstOrNull { selector ->
                val members = selector.optJSONArray("outbounds")
                members != null && (0 until members.length()).any { index ->
                    val outbound = byTag[members.optString(index)] ?: return@any false
                    outbound.optString("type") !in nonNodeTypes
                }
            }
    }
}
