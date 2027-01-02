package com.zeroproxy.android

import org.junit.Assert.assertEquals
import org.junit.Test

class ProfileParserTest {
    private val profile = """
        {"outbounds":[
          {"type":"direct","tag":"direct"},
          {"type":"vless","tag":"node-a","server":"example.com"},
          {"type":"urltest","tag":"♻️ 自动选择","outbounds":["node-a"]},
          {"type":"selector","tag":"🚀 节点选择","outbounds":["♻️ 自动选择","node-a","direct"],"default":"♻️ 自动选择"}
        ]}
    """.trimIndent()

    @Test
    fun extractsOnlyRealNodesAndCurrentSelection() {
        val parsed = ProfileParser.parse(profile)
        assertEquals("🚀 节点选择", parsed.selectorTag)
        assertEquals("♻️ 自动选择", parsed.selectedTag)
        assertEquals(listOf(NodeInfo("node-a", "vless")), parsed.nodes)
    }

    @Test
    fun selectsNodeInTheMainSelector() {
        val selected = ProfileParser.select(profile, "node-a")
        val parsed = ProfileParser.parse(selected)
        assertEquals("node-a", parsed.selectedTag)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsEmptySelector() {
        ProfileParser.parse(profile.replace(
            "\"outbounds\":[\"♻️ 自动选择\",\"node-a\",\"direct\"]",
            "\"outbounds\":[]",
        ))
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsDuplicateOutboundTags() {
        ProfileParser.parse(profile.replace(
            "{\"type\":\"vless\",\"tag\":\"node-a\",\"server\":\"example.com\"}",
            "{\"type\":\"vless\",\"tag\":\"node-a\",\"server\":\"example.com\"},{\"type\":\"vless\",\"tag\":\"node-a\",\"server\":\"example.org\"}",
        ))
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsMissingSelectorTag() {
        ProfileParser.parse(profile.replace("\"tag\":\"🚀 节点选择\"", "\"tag\":\"\""))
    }
}
