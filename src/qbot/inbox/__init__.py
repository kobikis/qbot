"""The Inbox: where everything qbot proposes waits for the Owner's Approve or Reject.

A Proposal is one call to a gateway tool marked for approval (`GatewayTool.proposal`, see
`qbot.gateway.tools`). deepagents' `interrupt_on` pauses the agent's run before the call
(ADR-0003, the only approval mechanism); the app records the call here, worded by the tool's
kind, and the Task waits. Approve or Reject resumes the thread with the decision
(`TaskService.after_decision`); the gateway runs an approved call once, and only as approved.
"""
