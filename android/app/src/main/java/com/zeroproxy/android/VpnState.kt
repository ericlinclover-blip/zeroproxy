package com.zeroproxy.android

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

data class NodeStatus(
    val tag: String,
    val type: String,
    val delayMs: Int? = null,
    val tested: Boolean = false,
)

data class VpnUiState(
    val connection: String = "disconnected",
    val message: String = "尚未连接",
    val selectedNode: String = "",
    val selectorTag: String = "",
    val mode: String = "smart",
    val nodes: List<NodeStatus> = emptyList(),
)

/** Activity 与 VpnService 共享的同一进程状态，避免轮询和 sticky broadcast. */
object VpnStateHolder {
    private val mutableState = MutableStateFlow(VpnUiState())
    val state: StateFlow<VpnUiState> = mutableState.asStateFlow()

    fun showProfile(profile: ParsedProfile, mode: String) {
        mutableState.update {
            it.copy(
                mode = mode,
                selectedNode = profile.selectedTag,
                selectorTag = profile.selectorTag,
                nodes = profile.nodes.map { node -> NodeStatus(node.tag, node.type) },
            )
        }
    }

    fun connection(connection: String, message: String) {
        mutableState.update { it.copy(connection = connection, message = message) }
    }

    fun selectedNode(tag: String) {
        mutableState.update { it.copy(selectedNode = tag) }
    }

    fun outbounds(items: List<NodeStatus>) {
        mutableState.update { it.copy(nodes = items) }
    }
}
