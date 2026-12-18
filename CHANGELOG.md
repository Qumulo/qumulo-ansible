# qumulo\.cluster Release Notes

**Topics**

- <a href="#v0-3-0">v0\.3\.0</a>
    - <a href="#release-summary">Release Summary</a>
    - <a href="#minor-changes">Minor Changes</a>
    - <a href="#breaking-changes--porting-guide">Breaking Changes / Porting Guide</a>
    - <a href="#removed-features-previously-deprecated">Removed Features \(previously deprecated\)</a>
    - <a href="#bugfixes">Bugfixes</a>
    - <a href="#known-issues">Known Issues</a>
    - <a href="#new-modules">New Modules</a>
- <a href="#v0-2-2">v0\.2\.2</a>
    - <a href="#release-summary-1">Release Summary</a>
    - <a href="#minor-changes-1">Minor Changes</a>
    - <a href="#bugfixes-1">Bugfixes</a>
    - <a href="#known-issues-1">Known Issues</a>
- <a href="#v0-2-1">v0\.2\.1</a>
    - <a href="#release-summary-2">Release Summary</a>
    - <a href="#known-issues-2">Known Issues</a>
- <a href="#v0-2-0">v0\.2\.0</a>
    - <a href="#release-summary-3">Release Summary</a>
    - <a href="#minor-changes-2">Minor Changes</a>
    - <a href="#breaking-changes--porting-guide-1">Breaking Changes / Porting Guide</a>
    - <a href="#security-fixes">Security Fixes</a>
    - <a href="#bugfixes-2">Bugfixes</a>
    - <a href="#known-issues-3">Known Issues</a>
    - <a href="#new-plugins">New Plugins</a>
        - <a href="#filter">Filter</a>
        - <a href="#test">Test</a>
- <a href="#v0-1-0">v0\.1\.0</a>
    - <a href="#release-summary-4">Release Summary</a>
    - <a href="#minor-changes-3">Minor Changes</a>
    - <a href="#deprecated-features">Deprecated Features</a>
    - <a href="#known-issues-4">Known Issues</a>
    - <a href="#new-plugins-1">New Plugins</a>
        - <a href="#filter-1">Filter</a>
        - <a href="#inventory">Inventory</a>
    - <a href="#new-modules-1">New Modules</a>
    - <a href="#new-roles">New Roles</a>

<a id="v0-3-0"></a>
## v0\.3\.0

<a id="release-summary"></a>
### Release Summary

0\.3\.0 adds object portal bridges\, which show the objects of an AWS S3 bucket or an Azure Blob container as files on a Cloud Native Qumulo cluster\, with <code>object\_portal\_bridge</code>\, <code>object\_portal\_refresh</code> and <code>bridge\_info</code>\. It also adds Frozen bridges\, which archive files to an S3 bucket\'s archive class\, with <code>frozen\_bridge</code>\, <code>frozen\_job</code> and <code>frozen\_delete</code>\. Both need Qumulo Core 7\.11\.0 or later and are a preview feature of Qumulo Core\, and Frozen bridges are not yet supported on Cloud Native Qumulo on Azure\. The release removes the deprecated <code>tenant\_id</code> option from <code>smb\_share</code>\, <code>nfs\_export</code> and <code>network\_config</code>\, so use <code>tenant</code> or <code>tenants</code>\, and fixes the wait of a decommission or a rebuild\'s drain for a lost edge whose pause had just finished\, and the message of <code>replication\_target</code>\'s wait\. It was tested on Qumulo Core 7\.10\.0\.4\, 7\.11\.0 and 7\.11\.1 and is still a pre\-release that is not supported for production use\.

<a id="minor-changes"></a>
### Minor Changes

* Capture\, adopt and clone \- A capture lists each bridge in <code>left\_out</code> from Qumulo Core 7\.11\.0\, since it never writes bridges\, and writes one line instead when the API user lacks <code>PRIVILEGE\_PORTAL\_SPOKE\_READ</code> to list them\.
* Network\, DNS and tenants \- From Qumulo Core 7\.11\.2\, <code>authoritative\_dns</code> sends its PATCH with <code>If\-Match</code>\. When another client changes the settings between the task\'s read and its write\, the task builds its write and diff again on a new read\, up to three attempts\.
* portal\_hub \- new option <code>pause\_seen\_at</code>\, which <code>portal\_pair</code> passes\: the UTC time just before its read that showed the portal PAUSING\. The module names a time it does not trust in <code>notes</code> or at the end of a failure\, and the role\'s note of a drained wait repeats that\.

<a id="breaking-changes--porting-guide"></a>
### Breaking Changes / Porting Guide

* cluster\_baseline\, edge\_rebuild \- <code>tenant\_id</code> on an inventory\'s share\, export or network is refused before any change\. Remove it\, and where its refusal says\, write <code>tenants\: \[\<name\>\]</code> on a flat share or export or <code>tenant\: \<name\></code> on a flat network in its place\.
* network\_info\, network\_config \- the network document\, and network\_config\'s result and diff\, no longer carry <code>tenant\_id</code>\, apart from <code>expected</code> and <code>observed</code>\. Read each network\'s <code>tenant</code>\, and <code>tenant\_info</code> for the networks each tenant holds\.

<a id="removed-features-previously-deprecated"></a>
### Removed Features \(previously deprecated\)

* network\_config \- the <code>tenant\_id</code> suboption of <code>frontend\_networks</code> is removed\. Name a network\'s tenant with <code>tenant</code>\; a task that still sets <code>tenant\_id</code> fails before any request\.
* smb\_share\, nfs\_export \- the <code>tenant\_id</code> option is removed\, and so is the <code>tenant\_id</code> of the shares and exports these modules\, <code>smb\_info</code> and <code>nfs\_info</code> return\. Name the tenant with <code>tenant</code>\, or <code>tenants</code> for several\; a task that still sets the option fails before any request\.

<a id="bugfixes"></a>
### Bugfixes

* Network\, DNS and tenants \- <code>authoritative\_dns</code> refuses an <code>fqdn</code> over 241 characters\, counted with its final dot\, on every release and before any request\, where it took up to 253 without the dot and Qumulo Core 7\.11\.2 refused the write\.
* Waits \- When <code>replication\_target</code>\'s wait for ESTABLISHED runs out after the target stopped answering\, the failure now gives the state as last read\, says nothing has been read since and quotes the last failed read\, instead of saying the record is still in that state\.
* portal\_pair\, edge\_rebuild \- when the edge is lost\, a decommission or a rebuild\'s drain no longer waits the whole timeout for a pause that finished just before <code>portal\_hub</code>\'s first read\; it fails that wait after the 60\-second grace and goes on to the deletes\.

<a id="known-issues"></a>
### Known Issues

* Bridges \- object portal bridges and Frozen bridges are a preview feature of Qumulo Core and may change in later releases\. A cluster can create one only when its license includes bridges or\, for an object portal bridge\, when Qumulo has set the cluster up for them\, so ask Qumulo to enable them\.
* Forks \- with fewer forks than hosts\, a queued host\'s wait for its spoke in <code>portal\_pair</code>\, which the baseline runs\, can time out early\. Set <code>\-f</code> to the host count or more\.
* Frozen bridges \- no thaw that <code>frozen\_job</code> starts has yet run to its end against a cluster\. Try a thaw on a few files first\, and read the job with <code>bridge\_info</code>\.
* Frozen bridges \- they are not yet supported on Cloud Native Qumulo on Azure\. Use them on Cloud Native Qumulo on AWS\.
* New portal pauses \- a pause soon after another task\'s <code>wait\: false</code> accept\, or after an interrupted accept and pause\, is refused if the link takes over a minute to come up\. Run again once ACTIVE\.
* Rebuild connection \- a replay run alone\, or a rebuild on managed networking to two or more tenants or of an edge with no managed interfaces\, checks that it keeps its connection only after the destroy\. Keep <code>qumulo\_allow\_management\_disruption</code> off so the replay stops before cutting itself off\.
* Restored owners \- local users\' and groups\' files replicate by NFS id\, so a restored file finds its owner only by id\. Give users a <code>uid</code> and groups a <code>gid</code>\, and turn on <code>map\_local\_ids\_to\_nfs\_ids</code>\.
* Role wait timeouts \- when <code>replication\_pair\_wait\_timeout</code> runs out on the wait for the source\'s record\, the task fails with no message that names the timeout\. Raise the timeout and run again\.
* S3 key rotation \- <code>s3\_access\_key</code> removes a key before it makes the new one\, so clients lose access until they hold the new secret\. Make a second key by hand and move clients to it first\.
* Second clone \- recloning a target 0\.1\.0 cloned is usually refused with <code>holds other host\_vars than this clone writes</code>\, and so can one 0\.2\.0 or 0\.2\.1 cloned beside an inventory that removes a tenant the target lacks\. Remove the file and rerun with <code>\-e clone\_edge\_allow\_configured\_target\=true</code>\.
* Second tenant \- creating a second tenant\, or deleting down to one\, rebinds every listener and ends every NFS and replication connection on the cluster\. Make such a change in a maintenance window\.
* Shared controllers \- a host\'s restore directory is owner\-only\, so once one user makes it\, other users\' restores and upgrades of that host fail\. Run them all as one user\, or give each user their own inventory and artifact directories\.
* Spoke root proposals after a lost write \- after a write whose answer is lost\, <code>portal\_spoke</code> sends none of the root proposals after it\, even when the write landed\. Run the task again\.
* Static routes \- creating a tenant\, or binding a network to a tenant\, removes the static routes of every node\, which the collection does not manage\. Add the routes again afterwards\.
* Unlicensed edges \- Qumulo Core does not upgrade an edge whose license expired\, or with none 30 days after forming\. First run <code>edge\_license\_complete\.yml</code> with its <code>qumulo\_capacity\.license\_document</code>\.
* Unreachable spokes \- a read\-only drain\, an unpause and some decommissions of a paused portal wait out the whole timeout\. Restore the link\, or lower <code>wait\_timeout</code> or <code>portal\_pair\_wait\_timeout</code>\.

<a id="new-modules"></a>
### New Modules

* qumulo\.cluster\.bridge\_info \- Read a Qumulo cluster\'s bridges\, its bridge availability\, and its Frozen jobs and deletes\.
* qumulo\.cluster\.frozen\_bridge \- Manage a Frozen bridge\, a directory whose files can be archived to the cloud\'s offline storage\.
* qumulo\.cluster\.frozen\_delete \- Start\, cancel or remove a Frozen delete\, which deletes files and folders on a Frozen bridge\.
* qumulo\.cluster\.frozen\_job \- Start\, cancel or remove a freeze or thaw job on a Frozen bridge\.
* qumulo\.cluster\.object\_portal\_bridge \- Manage an object portal bridge\, a directory that shows a bucket\'s objects as files\.
* qumulo\.cluster\.object\_portal\_refresh \- Refresh one file or directory of an object portal bridge from its bucket now\.

<a id="v0-2-2"></a>
## v0\.2\.2

<a id="release-summary-1"></a>
### Release Summary

0\.2\.2 is a bug\-fix release\. It fixes clones that name a removed tenant\, the network and connection checks of the rebuild preflight\, the messages of restore locks\, <code>portal\_hub</code>\'s writes after a lost connection\, and the messages and timeouts of waits\, and so closes several of 0\.2\.1\'s known issues\. It was tested on Qumulo Core 7\.10\.0\.3 to 7\.11\.1 and is still a pre\-release that is not supported for production use\.

<a id="minor-changes-1"></a>
### Minor Changes

* Documentation \- The troubleshooting reference no longer says a rerun clears <code>reads its type as null\, so the collection cannot judge it</code>\. To get a run through\, force\-delete the named portal by hand on both sides\, losing spoke writes the hub has not received\.

<a id="bugfixes-1"></a>
### Bugfixes

* Capture and clone \- <code>clone\_edge\.yml</code> no longer lists a tenant the inventory removes and the target lacks in a shared share\'s or export\'s <code>tenants</code>\, so the inventory no longer needs that tenant\'s <code>state\: absent</code> entry\. The written file\'s note on such a tenant also counts its shared copies\.
* Edge rebuild \- On managed networking\, a rebuild to one tenant that would cut the play\'s REST connection is now stopped before the drain\, with or without <code>qumulo\_allow\_management\_disruption</code>\, rather than after the old edge is destroyed\.
* Edge rebuild \- The capture written before the drain now also holds what <code>network\_info</code>\, <code>tenant\_info</code>\, <code>s3\_info</code> and <code>ftp\_info</code> read\, so the addresses of a network the rebuild drops are kept\.
* Edge rebuild \- The preflight now reports a VLAN\'s lost <code>mtu</code>\, refuses a HOST network listed for an edge on managed networking\, and no longer reports a VLAN as lost when only its other network is dropped\.
* Forks \- With fewer forks than hosts\, a queued host no longer times out early in the restore\'s and the failover\'s polls\, the failback\'s sync wait or the upgrade\'s portal wait\. Each host now gets its whole timeout once its turn comes\, and the upgrade\'s lock lease allows for it\.
* Networks and tenants \- Before any write\, the baseline now refuses a STATIC network with no <code>ip\_ranges</code>\, a HOST network with a netmask and no floating range\, and\, with two or more tenants\, a tenant\'s network on no frontend interface\. Each message says how to change the listing\.
* Passwords \- In <code>admin\_password\_rotate\.yml</code>\, a proxy\'s 401 to a read before the login no longer counts as the new password being refused\. The login task now fails with the <code>cluster\_guard</code> message\, and nothing is changed\.
* Portals \- A <code>portal\_hub</code> or <code>portal\_spoke</code> wait whose last poll at <code>wait\_timeout</code> read nothing now fails as <code>is not answering</code> or <code>is not ready</code>\, rather than naming the state of an earlier read\.
* Portals \- A hub that restarts during <code>portal\_hub</code>\'s wait after a write no longer fails the task\, or holds it past its poll interval\, while the module reads the path of a root another client proposed\.
* Portals \- After a lost accept or root authorization that the next read shows took\, with the portal as planned\, <code>portal\_hub</code> now sends the writes after it instead of failing\. Otherwise the task fails as before\, naming the writes not sent\.
* Portals \- After a lost write\, <code>portal\_spoke</code>\'s failure now names the root proposals it did not send\. Run the task again to send them\.
* Portals \- When <code>portal\_pair</code>\'s wait for the spoke runs out\, the failure now names <code>portal\_pair\_wait\_timeout</code> and what the spoke last showed\, or why its last read failed\. In an <code>edge\_rebuild</code> drain it names <code>edge\_rebuild\_drain\_timeout</code>\, unless <code>\-e</code> gave <code>portal\_pair\_wait\_timeout</code>\.
* Portals \- <code>portal\_hub</code> no longer sends a pause or a suspension of a DISCONNECTED portal while another client\'s change is under way\. It waits for that change to end\, or refuses after the grace\.
* Replication restore \- A permission error on a restore directory or lock that another user owns now says so\. Run every restore and upgrade of a host as one user\, or give each user their own inventory and artifact directories\.
* Replication restore \- A restore whose lock could not be taken now reports only that failure\, not a second <code>Could not read</code>\.
* Replication restore \- The refusal of a lock that no run holds\, in a directory this run cannot write\, now says so and who must act\. Have a user who can write the directory remove the lock\, or make the directory writable\.
* Replication restore \- The warning that the controller holds no rebuild report now names each directory it searched once\, not one directory twice\.
* Upgrades \- After a commit\, a read of the file system\'s root that is refused at once is now noted as <code>its file system could not be read\: \<error\></code>\, not as a timeout during a reboot\.
* Upgrades \- An upgrade wait in which no poll was answered\, or a reboot wait that made no poll\, no longer says the host still reads a state\. It says what was read when the wait began\, or what began it\, and that nothing has been read since\.
* Upgrades \- The plan now warns of a stopped restore whose lock names a records directory the upgrade does not scan\, and gives the command that finishes it\. Run that command after the upgrade\, then remove the locks the warning names\.
* Waits \- A wait whose polls get no answer now quotes <code>\<address\> unreachable\: \<reason\></code>\, not a retry limit of 0s\, which pointed at <code>retry\_timeout</code>\, a setting no wait uses\.

<a id="known-issues-1"></a>
### Known Issues

* Forks \- with fewer forks than hosts\, a queued host\'s wait for its spoke in <code>portal\_pair</code>\, which the baseline runs\, can time out early\. Set <code>\-f</code> to the host count or more\.
* New portal pauses \- a pause soon after another task\'s <code>wait\: false</code> accept\, or after an interrupted accept and pause\, is refused if the link takes over a minute to come up\. Run again once ACTIVE\.
* Rebuild connection \- a replay run alone\, or a rebuild on managed networking to two or more tenants or of an edge with no managed interfaces\, checks that it keeps its connection only after the destroy\. Keep <code>qumulo\_allow\_management\_disruption</code> off so the replay stops before cutting itself off\.
* Restored owners \- local users\' and groups\' files replicate by NFS id\, so a restored file finds its owner only by id\. Give users a <code>uid</code> and groups a <code>gid</code>\, and turn on <code>map\_local\_ids\_to\_nfs\_ids</code>\.
* Role wait timeouts \- when <code>replication\_pair\_wait\_timeout</code> runs out on the wait for the source\'s record\, the task fails with no message that names the timeout\. Raise the timeout and run again\.
* S3 key rotation \- <code>s3\_access\_key</code> removes a key before it makes the new one\, so clients lose access until they hold the new secret\. Make a second key by hand and move clients to it first\.
* Second clone \- recloning a target 0\.1\.0 cloned is usually refused with <code>holds other host\_vars than this clone writes</code>\, and so can one 0\.2\.0 or 0\.2\.1 cloned beside an inventory that removes a tenant the target lacks\. Remove the file and rerun with <code>\-e clone\_edge\_allow\_configured\_target\=true</code>\.
* Second tenant \- creating a second tenant\, or deleting down to one\, rebinds every listener and ends every NFS and replication connection on the cluster\. Make such a change in a maintenance window\.
* Shared controllers \- a host\'s restore directory is owner\-only\, so once one user makes it\, other users\' restores and upgrades of that host fail\. Run them all as one user\, or give each user their own inventory and artifact directories\.
* Spoke root proposals after a lost write \- after a write whose answer is lost\, <code>portal\_spoke</code> sends none of the root proposals after it\, even when the write landed\. Run the task again\.
* Static routes \- creating a tenant\, or binding a network to a tenant\, removes the static routes of every node\, which the collection does not manage\. Add the routes again afterwards\.
* Unlicensed edges \- Qumulo Core does not upgrade an edge whose license expired\, or with none 30 days after forming\. First run <code>edge\_license\_complete\.yml</code> with its <code>qumulo\_capacity\.license\_document</code>\.
* Unreachable spokes \- a read\-only drain\, an unpause and some decommissions of a paused portal wait out the whole timeout\. Restore the link\, or lower <code>wait\_timeout</code> or <code>portal\_pair\_wait\_timeout</code>\.
* Wait messages \- when <code>replication\_target</code>\'s wait for ESTABLISHED runs out after the target stopped answering\, it says the record is still PENDING\, as last read\. Check that the target answers before raising <code>wait\_timeout</code>\.

<a id="v0-2-1"></a>
## v0\.2\.1

<a id="release-summary-2"></a>
### Release Summary

0\.2\.1 changes no code\. It rewrites the changelog for readers\, condensing the entries of 0\.2\.0 and 0\.1\.0 and grouping them by area\, and each release now lists its known issues\; what those releases hold is otherwise unchanged\. 0\.2\.1 holds the same code as 0\.2\.0\, tested on Qumulo Core 7\.10\.0\.3 to 7\.11\.1\, and is still a pre\-release that is not supported for production use\.

<a id="known-issues-2"></a>
### Known Issues

* Clone tenant lists \- a cloned share or export\'s <code>tenants</code> list keeps a tenant the inventory declares absent\, even one the target lacks\. Keep that absent entry\, or the baseline refuses the share\.
* Forks \- with fewer forks than hosts\, a queued host\'s wait for its portals in <code>upgrade\.yml</code> or <code>portal\_pair</code>\, which the baseline runs\, can time out early\. Set <code>\-f</code> to the host count or more\.
* Network shapes \- a new STATIC network with no <code>ip\_ranges</code>\, or a HOST network with a <code>netmask</code> and no <code>floating\_ip\_ranges</code>\, fails at the network step\, not before any write\. Give it the ranges\.
* New portal pauses \- a pause soon after another task\'s <code>wait\: false</code> accept\, or after an interrupted accept and pause\, is refused if the link takes over a minute to come up\. Run again once ACTIVE\.
* Portal writes after a lost connection \- after a lost write that did land\, <code>portal\_hub</code> and <code>portal\_spoke</code> stop the run and leave the writes after it unsent\. Run the task again\.
* Rebuild MTU \- a VLAN the replay builds from listings with no <code>mtu</code> comes back without its MTU\, and nothing says so\. Give <code>mtu</code> in each listing of a network on that VLAN\.
* Rebuild connection \- on managed networking or in a replay alone\, some checks run only after the destroy\. Keep <code>qumulo\_allow\_management\_disruption</code> off so the replay stops before cutting itself off\.
* Rebuild interfaces \- on managed networking\, a rebuild to two or more tenants can put a network on no interface\, unchecked\. List it under its tenant with <code>vlan\_id</code>\, or in <code>frontend\_vlans</code>\.
* Rebuild record \- the rebuild\'s capture holds no network or tenant settings\, so a network dropped as drift keeps only its name\. Run <code>capture\.yml</code> on the edge first\, and keep its file\.
* Restored owners \- local users\' and groups\' files replicate by NFS id\, so a restored file finds its owner only by id\. Give users a <code>uid</code> and groups a <code>gid</code>\, and turn on <code>map\_local\_ids\_to\_nfs\_ids</code>\.
* Role wait timeouts \- when <code>portal\_pair\_wait\_timeout</code> or <code>replication\_pair\_wait\_timeout</code> runs out\, the task fails with no message that names the timeout\. Raise the timeout and run again\.
* S3 key rotation \- <code>s3\_access\_key</code> removes a key before it makes the new one\, so clients lose access until they hold the new secret\. Make a second key by hand and move clients to it first\.
* Second clone \- recloning a target 0\.1\.0 cloned is usually refused with <code>holds other host\_vars than this clone writes</code>\. Remove the file and rerun with <code>\-e clone\_edge\_allow\_configured\_target\=true</code>\.
* Second tenant \- creating a second tenant\, or deleting down to one\, rebinds every listener and ends every NFS and replication connection on the cluster\. Make such a change in a maintenance window\.
* Shared controllers \- a host\'s restore directory is owner\-only\, so once one user makes it\, others\' restores and upgrades of that host fail with <code>Could not read</code> or <code>Could not list</code>\. Use one user\.
* Static routes \- creating a tenant\, or binding a network to a tenant\, removes the static routes of every node\, which the collection does not manage\. Add the routes again afterwards\.
* Stopped restores \- if a stopped restore kept its records outside the directories an upgrade scans\, the upgrade takes over its lock with only a warning\. Finish stopped restores before upgrading\.
* Unlicensed edges \- Qumulo Core does not upgrade an edge whose license expired\, or with none 30 days after forming\. First run <code>edge\_license\_complete\.yml</code> with its <code>qumulo\_capacity\.license\_document</code>\.
* Unreachable spokes \- a read\-only drain\, an unpause and some decommissions of a paused portal wait out the whole timeout\. Restore the link\, or lower <code>wait\_timeout</code> or <code>portal\_pair\_wait\_timeout</code>\.
* Wait messages \- a wait that times out unanswered quotes <code>retry limit \(0s\)</code>\, and some give a state read before the host stopped answering as current\. Raise the wait\'s timeout\, not <code>retry\_timeout</code>\.

<a id="v0-2-0"></a>
## v0\.2\.0

<a id="release-summary-3"></a>
### Release Summary

0\.2\.0 runs on more controllers and clusters\, needing ansible\-core 2\.16 or later and Qumulo Core 7\.10\.0\.3 or later\, and changes how the collection connects to a cluster\. Every module now takes <code>cluster</code>\, the name of an inventory host whose <code>qumulo\_\*</code> variables give the connection\, and the roles name the clusters they reach by inventory host\. Anyone who passes connection options through <code>module\_defaults</code> or <code>QUMULO\_\*</code> environment variables\, keeps consents such as <code>qumulo\_allow\_management\_disruption</code> in the inventory\, or sets <code>reboot\_set\_size</code> should read Breaking Changes / Porting Guide first\. Portals can be paused or suspended on Qumulo Core 7\.11\.0 and later\, and most of the release is fixes for node restarts\, lost or raced writes\, null variables and edge rebuilds\, with three security fixes\. It was tested on Qumulo Core 7\.10\.0\.3 to 7\.11\.1 and is still a pre\-release that is not supported for production use\.

<a id="minor-changes-2"></a>
### Minor Changes

* Capture and clone \- When the written <code>host\_vars</code> file holds a value for a variable the inventory sets to null\, the file\'s header and the run\'s output name it\.
* Capture and clone \- <code>capture\.yml</code> with <code>qumulo\_adopt</code> and <code>clone\_edge\.yml</code> print the items the written <code>host\_vars</code> file leaves out\.
* Capture and clone \- <code>clone\_edge\.yml</code> refuses a source outside the inventory whose name holds a colon or a square bracket\.
* Connections \- A failure that means the cluster is not ready yet\, such as a gateway answering while a node restarts\, sets <code>cluster\_not\_ready\: true</code> in the result\.
* Connections \- A task with neither <code>cluster</code> nor <code>api\_host</code> connects with its play host\'s <code>qumulo\_\*</code> variables\, so plays no longer need a <code>module\_defaults</code> header\.
* Connections \- Every module that talks to a cluster takes <code>cluster</code>\, the name of an inventory host whose <code>qumulo\_\*</code> variables give the connection\.
* Connections \- The <code>connection\_setting</code> filter gives the user\, port\, certificate setting\, CA path or expected UUID a host\'s connection uses\.
* Connections \- The collection\'s playbooks and the <code>replication\_failover</code> role refuse a host without <code>qumulo\_api\_host</code> before they connect to it\.
* Connections \- <code>admin\_password\_rotate\.yml</code>\, <code>cluster\_baseline</code> and <code>edge\_rebuild</code> read each connection setting as the modules do\, so their own checks see a setting that comes from <code>QUMULO\_\*</code>\.
* Documentation \- The README\'s tested\-versions table gives each Qumulo Core build 0\.2\.0 was tested on and how\.
* Documentation \- The <code>portal\_hub</code> and <code>portal\_spoke</code> documentation lists every portal state and the <code>paused</code> and <code>suspended</code> types of Qumulo Core 7\.11\.0\.
* Documentation \- The <code>portal\_spoke</code> documentation of <code>roots</code> says when a mismatched hub root is detected and when a returned <code>spoke\_root</code> is null\.
* Documentation \- The <code>smb\_info</code> sessions sample shows the user key the cluster returns\, and the documentation describes the session credential added in Qumulo Core 7\.11\.0\.
* Documentation \- The <code>ssl\_ciphers</code> documentation says which releases refuse a TLS 1\.2 cipher list such as <code>ALL</code>\.
* Edge rebuild \- A rebuilt edge comes back with the portal type the inventory declares\, paused or suspended included\.
* Edge rebuild \- Refusals give the <code>\-e</code> to pass for <code>ignore\_drift</code> or <code>acknowledge</code>\, and the closing message details each acknowledged area\.
* Edge rebuild \- The new <code>edge\_rebuild\_pass\_network\_delay</code> variable\, default <code>5</code>\, sets the seconds between network status reads while the replay waits for the new edge\.
* Edge rebuild \- The preflight\'s <code>unreplayable\[\]\.detail</code> strings for the <code>network</code> area now give the network\'s name and the values it loses\.
* Edge rebuild \- The rebuild report adds <code>baseline\_step\_2\_reads</code>\, what the baseline first read on the new edge\, to compare with <code>pass\_model</code>\, and <code>pass\_network\_wait</code>\, the replay\'s wait for the new edge\'s network\.
* Edge rebuild \- <code>edge\_rebuild\_preflight</code> returns <code>pass\_model</code>\, the tenants and network it expects the new edge to have after the tenant 1 pass\.
* Edge rebuild \- <code>edge\_rebuild\_preflight</code> returns <code>unconfirmed</code>\, the checks it passed without knowing whether the replay keeps its connection\, and the role prints it\.
* Edge rebuild \- <code>edge\_rebuild\_preflight</code> takes more options from the role\, so failures such as the NFSv4\.1 nested\-export refusal come before the drain\.
* Licensing \- The collection stays MIT apart from named GPL\-3\.0\-or\-later files\, which now include the connection action plugin every module runs under\.
* Networks and tenants \- Each <code>tenancy\_plan</code> verdict has a <code>moved</code> key\, true for a write judged on <code>qumulo\_api\_host\_after</code>\.
* Plugins \- The <code>spoke\_root</code> filter gives the portal spoke root a path is or lies under\, and <code>seconds\_since</code> gives the whole seconds from a timestamp to now\.
* Plugins \- The new <code>stored\_vars</code> filter\, which the roles\' consent checks use\, and the <code>carries\_host\_network</code> and <code>polled\_past</code> tests\, which their waits use\, are documented for use in plays too\.
* Portals \- On hubs before Qumulo Core 7\.10\.3\, removing an accepted read\-write portal needs the data\-loss consent since it cannot be drained\, and a DEGRADED portal counts as an unreachable edge\.
* Portals \- With <code>state\: absent</code>\, <code>portal\_spoke</code> and <code>portal\_hub</code> wait up to 60 seconds on a paused or suspended portal that briefly reads disconnected\.
* Portals \- With a paused or suspended portal\, <code>cluster\_baseline</code> skips directories\, ACLs\, shares and exports under spoke roots and warns which to apply later\.
* Portals \- <code>portal\_hub</code> refuses to pause or suspend a portal the hub reads as disconnected\, and waits for a drain to end before it sends another type\.
* Portals \- <code>portal\_hub</code> sets a portal\'s <code>type</code> to <code>paused</code> or <code>suspended</code> on Qumulo Core 7\.11\.0 or later\, and a timed\-out wait names the state it waited for\.
* Portals \- <code>portal\_info</code> takes <code>spoke\_cluster\_uuid</code> to read only one spoke\'s hub portal\.
* Portals \- <code>portal\_pair\_type</code> and <code>qumulo\_portal\.type</code> accept <code>paused</code> and <code>suspended</code> on 7\.11\.0 or later hubs\, and the role reapplies the declared type on every run\.
* Replication restore \- A check run of the <code>replication\_pair</code> role\'s <code>restore\.yml</code> reports a restore lock it would be refused or take over\, and writes nothing\.
* Replication restore \- The <code>restore\_report\_claims</code> filter takes a list of directories as well as one\.
* Replication restore \- <code>replication\_restore\_lock</code> takes <code>paths</code>\, a list of lock files to take together\, and <code>artifact\_dir</code>\, which each lock records\.
* Replication restore \- <code>upgrade\_plan</code> refuses a host whose live restore lock lies outside the directories the run locks\, as after a change of artifact directory\, and <code>cluster\_upgrade</code> renews its locks at each hop\.
* Supported versions \- Before Qumulo Core 7\.10\.3\, <code>authoritative\_dns</code> refuses a nonzero <code>record\_ttl\_seconds</code>\, and <code>authoritative\_dns</code>\, <code>network\_info</code> and <code>capture\_info</code> return it as null\.
* Supported versions \- Before Qumulo Core 7\.10\.3\, <code>capture\_info</code> says to declare <code>qumulo\_portal</code> by hand for a spoke portal whose hub path it cannot read\.
* Supported versions \- Before Qumulo Core 7\.10\.3\, <code>portal\_hub</code> refuses a change of type to <code>read\_only</code>\, so <code>portal\_pair\_type\: read\_only</code> fails on such a hub\.
* Supported versions \- The collection now declares ansible\-core 2\.16 to 2\.19 too\, with 2\.16 and 2\.18 tested and Python 3\.11 or later\, though on 2\.16 to 2\.18 an inline <code>\!vault</code> role secret must move to a <code>vault\_</code> variable\.
* Supported versions \- The minimum Qumulo Core release drops from 7\.10\.3 to 7\.10\.0\.3\, and <code>cluster\_guard</code> warns only below 7\.10\.0\.3\.
* Supported versions \- <code>ansible\-galaxy</code> before 2\.21 does not read the declared ansible\-core range when it installs\, so pin a release that declares your ansible\-core\.

<a id="breaking-changes--porting-guide-1"></a>
### Breaking Changes / Porting Guide

* Address move \- with <code>qumulo\_api\_host\_after</code> set\, some writes are refused\. Unset it if the old address stays\, or behind NAT or a load balancer use <code>\-e qumulo\_allow\_management\_disruption\=true</code>\.
* CA path \- a null or empty <code>qumulo\_ca\_path</code> now falls back to <code>QUMULO\_CA\_PATH</code>\, not the system trust store\. Leave <code>QUMULO\_CA\_PATH</code> unset to keep the trust store\, or set <code>qumulo\_ca\_path</code>\.
* Certificate checks \- portal\, replication\, rebuild\, restore\, failover and <code>edge\_license\_complete\.yml</code> runs now verify when <code>qumulo\_validate\_certs</code> is null or empty\. Set <code>false</code> where none is meant\.
* Empty options \- a null or empty <code>api\_host</code> is refused\, and on a host with <code>qumulo\_\*</code> variables an empty <code>api\_token</code> or <code>expected\_cluster\_uuid</code> counts as unset\. Give <code>api\_host</code> a value beside them\.
* Environment \- with several clusters\, a host leaving a setting other than its CA path or timeouts to <code>QUMULO\_\*</code> is refused\. Set it per host\, or share it with an <code>env</code> lookup in <code>group\_vars/all</code>\.
* Info modules \- during a node restart\, an info module now fails where it listed a subset as unavailable\. Run it again once the node is back\.
* Inventory clone source \- an inventory host as <code>clone\_edge\_source</code> is refused while any <code>clone\_edge\_source\_\*</code> variable is set\. Remove those variables when the source is an inventory host\.
* Inventory consents \- a consent such as <code>qumulo\_allow\_management\_disruption</code> or <code>qumulo\_adopt</code> set there to anything but null or false stops the run\. Move it to <code>\-e</code> on a run limited with <code>\-l</code>\.
* Network \- a move from DHCP to static addresses that drops the play\'s address is refused\. Give <code>\-e qumulo\_allow\_management\_disruption\=true</code> on a run limited to the cluster\.
* Outside clone source \- it takes only timeouts from <code>QUMULO\_\*</code>\, and the target then takes no credential from <code>QUMULO\_\*</code>\. Give each a credential\, and the source <code>clone\_edge\_source\_ca\_path</code>\.
* Pair options \- <code>replication\_pair\_source</code>\, <code>replication\_pair\_target</code>\, <code>replication\_pair\_target\_port</code> and <code>replication\_pair\_target\_capacity</code> are refused\. Name hosts\, adding others with <code>add\_host</code>\.
* Pairing roles \- <code>portal\_pair\_hub</code>\, <code>portal\_pair\_spoke</code>\, <code>replication\_pair\_source\_host</code> and <code>replication\_pair\_target\_host</code> take host names\. Give each <code>qumulo\_api\_host</code> and <code>qumulo\_cluster\_uuid</code>\.
* Play consents \- most consents in a play\'s <code>vars</code> or <code>vars\_files</code>\, <code>qumulo\_allow\_management\_disruption</code> included\, now silently have no effect\. Give them with <code>\-e</code> on a run limited with <code>\-l</code>\.
* Playbooks \- in a one\-cluster inventory\, playbooks take a host\'s unset settings from <code>QUMULO\_\*</code>\, so <code>QUMULO\_VALIDATE\_CERTS\=false</code> turns verification off\. Set <code>qumulo\_validate\_certs</code> per host\.
* Reboots \- <code>reboot\_set\_size</code> and <code>qumulo\_upgrade\_reboot\_set\_size</code> are removed\, and reboots use Qumulo Core\'s group size\. Remove both\, and time reboots with <code>qumulo\_upgrade\_maintenance\_windows</code>\.
* Rebuild portal type \- a rebuild stops when the portal\'s type differs from <code>qumulo\_portal\.type</code>\, where 0\.1\.0 made it read\-write\. Declare it\, or give <code>\-e edge\_rebuild\_ignore\_drift\=true \-l \<edge\></code>\.
* Rebuild variables \- a rebuild refuses <code>\-e portal\_pair\_state</code> and <code>\-e portal\_pair\_allow\_data\_loss</code>\. Leave <code>portal\_pair\_state</code> off\, and give <code>\-e edge\_rebuild\_allow\_data\_loss\=true \-l \<edge\></code> instead\.
* Release format \- <code>edge\_license\_complete\.yml</code> refuses a <code>qumulo\_replication\_release</code> that is not a list of entries\. Give it as JSON\, as <code>\-e \'\{\"qumulo\_replication\_release\"\: \[\"\<entry\>\"\]\}\'</code>\.
* Role connections \- <code>connections\.yml</code> and <code>replication\_pair\_connections</code> are removed\, and <code>replication\_failover\_connections</code> is ignored\. Use each host\'s <code>qumulo\_\*</code> variables and <code>cluster\: \<host\></code>\.
* Role consents \- <code>portal\_pair\_allow\_data\_loss</code> and <code>replication\_pair\_release</code> are ignored in the inventory and play vars\. Pass them as role parameters or in the include\'s <code>vars</code>\.
* Role hosts \- a role task on a host with no <code>qumulo\_\*</code> connection variables is refused instead of reaching the cluster <code>QUMULO\_\*</code> names\. Set <code>qumulo\_api\_host</code> for every host a role runs on\.
* Task connections \- on a host with <code>qumulo\_\*</code> connection variables\, a task without <code>api\_host</code> uses <code>qumulo\_api\_host</code>\, which must be set\, and cannot give credentials\. Give <code>api\_host</code> with them\.
* Untested ansible\-core \- the start checks read the inventory through an interface ansible\-core does not publish\, so they can stop runs on an untested release\. Run a tested one\, such as 2\.18 or 2\.21\.
* Upgrade address \- a host with <code>qumulo\_upgrade\_api\_host</code> is refused when <code>\-e</code>\, <code>include\_vars</code> or a fact overrides <code>qumulo\_api\_host</code>\. Leave that to the inventory\, or run <code>upgrade\.yml</code> alone\.
* Upgrade address in play vars \- <code>upgrade\.yml</code> refuses a <code>qumulo\_upgrade\_api\_host</code> in a play\'s <code>vars</code>\. Set it in the inventory or with <code>\-e</code>\.
* Upgrade results \- the <code>upgrade</code> module\'s and the report\'s <code>reboot</code> lose <code>set\_size</code>\, and <code>plan\.reboot</code> holds only <code>mode</code>\. Stop reading <code>set\_size</code> from them\.
* Variable checks \- unknown keys or invalid values in portal\, replication and upgrade image variables are refused before any write\. Correct or remove the key or value the error names\.
* local\_user \- deleting the user the play connects as is refused\, and <code>cluster\_baseline</code> never deletes it\. Set <code>allow\_management\_disruption\: true</code> on the task\, or connect as another user\.
* module\_defaults \- a task naming <code>cluster</code>\, as role tasks reaching other hosts now do\, refuses connection options from <code>module\_defaults</code>\. Keep only <code>request\_timeout</code> and <code>retry\_timeout</code> there\.
* portal\_spoke \- a new spoke root is refused where the task leaves out a root with the same directory name and hub root\, as after a rename\. List the existing root in its place\, or list both\.
* replication\_pair keys \- a direct run now applies the relationship\'s <code>strict\_capacity</code>\, <code>target\_gone</code> and <code>previous\_target\_cluster\_uuids</code>\. Drop keys 0\.1\.0 ignored\, and variables contradicting one\.

<a id="security-fixes"></a>
### Security Fixes

* A null\, empty\, misspelt\, <code>y</code> or <code>t</code> <code>qumulo\_validate\_certs</code> no longer turns verification off for portal\, replication\, rebuild\, restore\, failover and <code>edge\_license\_complete\.yml</code> connections\.
* Set <code>expected\_cluster\_uuid</code>\, or <code>qumulo\_cluster\_uuid</code> for each host\, so the identity checks run\.
* With <code>expected\_cluster\_uuid</code> set\, <code>network\_config</code> and the baseline\'s network step check the cluster at <code>api\_host\_after</code> before sending it a token\.
* With <code>expected\_cluster\_uuid</code> set\, a module checks the cluster\'s identity before each repeat login\, so it never sends the password again to a cluster that is not the expected one\.

<a id="bugfixes-2"></a>
### Bugfixes

* Active Directory \- A join or settings change cut short by a lost node now fails\, and a leave cut short that way warns that the computer account may remain\.
* Active Directory \- A request whose check or wait fails after it was sent now fails with <code>changed\: true</code> and names it\, and with <code>wait</code> a request lost on the way is no longer reported done\.
* Active Directory \- After a join with <code>domain\_netbios\: \"\"</code>\, later runs accept the NetBIOS name the cluster derived instead of failing\.
* Active Directory \- <code>ad\_domain</code> no longer reports a change on every run for <code>domain\_controllers</code> or <code>base\_dn</code> values with extra spaces\, empty items or line breaks\.
* All modules \- A 200 answer that is not JSON\, or a login answer with no session token\, now fails with a clear message instead of a Python traceback\.
* All modules \- A 404 with no Qumulo Core error class\, or a login answered 404 or 5xx\, as from a gateway while a node restarts\, now means the cluster is not ready\, so no module creates an object that exists\.
* All modules \- A proxy or load balancer at <code>api\_host</code> that refuses the identity check now fails the task at once\, saying something in front of the cluster refused it\, where waits used to run to their timeout\.
* All modules \- A read sent without credentials and refused with 401 or 403 no longer tells you to check <code>api\_username</code>\, <code>api\_password</code> or privileges\.
* All modules \- <code>retry\_timeout</code> now bounds the whole request\, so a task against a failing cluster gives up after about <code>retry\_timeout</code> rather than three times that\.
* Capture and clone \- A capture now lists in <code>left\_out</code>\, with a note\, a network no tenant holds and a VLAN that carries no network\, which a replay of the capture would misplace or remove\.
* Capture and clone \- A captured inventory with a paused or suspended portal now replays\, because its addresses are kept and <code>paused</code> and <code>suspended</code> are accepted portal types\.
* Capture and clone \- In <code>clone\_edge\.yml</code>\, a <code>false</code>\, <code>0</code>\, empty list or empty string in the target inventory now counts as set\, so the clone no longer replaces it with the source\'s value\.
* Capture and clone \- When the target inventory defines <code>qumulo\_tenants</code>\, the clone now keeps the shares and exports of the source\'s tenants instead of dropping them\.
* Capture and clone \- With <code>qumulo\_adopt</code>\, a share or export captured with <code>tenants\: all</code> now still lists the tenants the inventory removes\, so the baseline no longer refuses to delete those tenants\.
* Changes made by other clients \- A task now reports <code>changed\: false</code> when another client already made the same change\, membership changes in <code>local\_group</code> and <code>role\_member</code> included\.
* Changes made by other clients \- After an HTTP 412 on a change or a delete\, modules such as <code>smb\_share</code>\, <code>tenant</code> and <code>role</code> re\-read the object and try again\, up to three attempts in all\, keeping others\' changes to unset options\.
* Changes made by other clients \- An object another client renamed\, moved or deleted during the task now stops it with a message that says so\, and a renamed object is no longer renamed back\.
* Changes made by other clients \- The check after a write compares only the options the task sets\, so another client\'s change elsewhere no longer fails it with <code>did not converge</code>\.
* Changes made by other clients \- With <code>state\: absent</code>\, an object another client already deleted gives <code>changed\: false</code> and a note\, an S3 key only once a fresh listing confirms it is gone\.
* Edge cache resize \- A null <code>edge\_cache\_resize\_plan\_only</code> no longer makes a check run carry out the resize\, and a null <code>edge\_rebuild\_reinstall\_tasks</code> no longer stops the edges after it\.
* Edge cache resize \- On the rebuild route\, replication release and restore variables are refused before the rebuild starts\, so they no longer end the run for every later edge\.
* Edge rebuild \- A portal hub or replication peer with no <code>qumulo\_api\_host</code> is now refused by name before the drain\.
* Edge rebuild \- In a rebuild done in one run\, the replay now reads <code>qumulo\_allow\_deferred\_policy\_lock\_keys</code> when it is set in the <code>vars</code> around the role\.
* Edge rebuild \- Inventory mistakes that the baseline used to catch only after the old edge was destroyed are now refused before the drain\.
* Edge rebuild \- The predestroy record is written before each drain starts\, so a run that stops during a drain leaves a record the next run reads\.
* Edge rebuild \- The replay now waits for the new edge to apply its first network before checking it\, so the rebuild no longer fails after the old edge is destroyed\.
* Edge rebuild preflight \- More of the baseline\'s network\, interface and connection checks now run before the drain\, so a rebuild that would cut off its own REST access fails early\.
* Edge rebuild preflight \- Networks and network settings a rebuild would lose are now reported as drift\, so some rebuilds now need them listed or acknowledged\.
* Edge rebuild preflight \- Numeric tenant names and network ids are accepted\, malformed network lists get a clear message\, and the <code>local\_data</code> refusal names its snapshots and skips deleting ones\.
* Edge rebuild preflight \- Refusals now say how to fix a <code>qumulo\_management\_network</code> no remaining tenant holds\, and when an undeclared spoke root may be a listed root a rename moved\.
* Edge rebuild preflight \- The preflight stops before the destroy on a frontend VLAN\, backend\-bond network or static network 1 the rebuild would lose\, and on a VLAN or network declared twice\.
* Edge rebuild preflight \- With tenant 1 declared absent\, a backend\-bond network in <code>qumulo\_network\.frontend\_networks</code> with no tenant is now kept unbound instead of refused\.
* Inventory checks \- A malformed <code>qumulo\_replication\_release</code> is now refused before anything is written\, and an empty one means no release\.
* Inventory checks \- A replication target path in <code>qumulo\_directories</code> with extra keys\, <code>state\: absent</code> or no <code>path</code> is now refused before anything is written\.
* Inventory checks \- A required key set to null\, such as <code>qumulo\_ad\.domain</code> or <code>qumulo\_ssl\.certificate</code>\, is now refused before anything is written\.
* Inventory checks \- Entries in <code>qumulo\_replication\_relationships</code> or <code>qumulo\_directories</code> that are not mappings\, or whose <code>state</code> is not <code>present</code> or <code>absent</code>\, are refused before any write\.
* Local users\, groups and roles \- Changing the password of a user the play connects as with a token no longer makes every later task fail\.
* Local users\, groups and roles \- The baseline refuses local users or groups with no name\, built\-in ones declared <code>absent</code>\, and names that differ only in letter case\, before anything is written\.
* Local users\, groups and roles \- The refusal to change the connecting user\'s password or remove it from a role now finds that user by id\, so other spellings and domain users are caught\.
* Local users\, groups and roles \- User\, group and member names now match in any letter case\, as the cluster does\, so <code>state\: absent</code> no longer leaves a differently cased user in place\.
* Local users\, groups and roles \- <code>role</code> no longer reports a change on every run\, or fails with <code>did not converge</code>\, when a privilege is listed twice\.
* Lost or failed writes \- After a lost connection\, <code>local\_group</code>\, <code>role\_member</code>\, <code>filesystem\_settings</code>\, <code>s3\_bucket</code> and <code>security\_key</code> check whether the write took and send the rest\.
* Lost or failed writes \- After a lost upload\, <code>ssl\_certificate</code> no longer claims it installed the certificate\, and returns <code>maybe\_applied\: true</code> and what each address serves\.
* Lost or failed writes \- More failures\, a failed check after a write included\, now carry the cluster\'s <code>status</code> and <code>error\_class</code>\, or <code>cluster\_unanswered</code>\.
* Lost or failed writes \- When a request fails after a write was accepted\, the task fails with <code>changed\: true</code> and names the writes it made\, a partly created <code>directory</code> included\.
* Lost or failed writes \- When a write\'s answer is lost and the cluster then shows other values\, the result includes <code>expected</code> and <code>observed</code>\.
* Lost or failed writes \- When a write\'s connection is lost and the read that checks it fails\, the task fails with <code>changed\: true</code> and <code>maybe\_applied\: true</code>\.
* Lost or failed writes \- With <code>\-\-diff</code>\, the before state of <code>replication\_relationship</code> and <code>network\_config</code> now shows the read the write was built on\, not another client\'s later change\.
* Networks and tenants \- A network change that would drop the address the play connects to\, a host name or <code>api\_host\_after</code> included\, is now refused before the write\, in check mode too\.
* Networks and tenants \- A step refused because it would cut off the connection now tells you to pass <code>\-e qumulo\_allow\_management\_disruption\=true</code>\.
* Networks and tenants \- A tenancy or network write that moves the management address to <code>qumulo\_api\_host\_after</code> is no longer refused when the new address keeps REST\.
* Networks and tenants \- A tenant\'s <code>v4\_enabled</code> given as the string <code>\"false\"</code> now reads as off\, and an invalid one is refused before any write\.
* Networks and tenants \- <code>tenant</code> with <code>state\: absent</code> now re\-reads the tenant and its contents just before the delete\, so recent changes by other clients are judged correctly\.
* Nexus registration \- <code>nexus\_registration</code> with <code>state\: absent</code> now reports <code>changed\: false</code> when no write is needed\.
* Portals \- A paused or suspended portal is decommissioned without a drain\, and a <code>portal\_pair\_state\: absent</code> left in the inventory no longer makes the next baseline decommission it\.
* Portals \- A portal whose type the cluster reports as null now fails with a clear message instead of a Python traceback\.
* Portals \- After a lost write\, <code>portal\_hub</code> checks the portal against the task\, names the writes it did not send\, and no longer waits for a change it never sent\.
* Portals \- When a wait runs out\, <code>portal\_hub</code> names each root never authorized\, and its refusal of an unproposed hub root names the roots the hub portal holds\.
* Portals \- <code>portal\_hub</code> with <code>wait</code> no longer waits out its timeout on newly proposed roots\, a <code>spoke\_hosts</code> change or a suspended portal\, and <code>wait\: false</code> no longer polls to <code>wait\_timeout</code>\.
* Portals \- <code>portal\_spoke</code> refuses a second spoke root for a hub root whose spoke root a rename moved\, and no longer tells you to change a paused or suspended portal\'s type\.
* Replication \- A restore now fails an edge whose target host has no <code>qumulo\_api\_host</code>\, instead of possibly reading the wrong cluster\.
* Replication \- Restores\, failovers and upgrades now look for restore locks\, records and reports in every artifact directory\, so an upgrade no longer misses a running restore\.
* Replication \- <code>replication\_failover\_artifact\_dir</code> no longer has a default and is now one more directory to look in\, not the only one\.
* Roles and playbooks \- A <code>qumulo\_management\_network</code> set to <code>\"\"</code> now counts as unset\, the same as null\.
* Roles and playbooks \- A null or empty connection variable such as <code>qumulo\_api\_port</code> or <code>qumulo\_api\_username</code> now takes its default instead of port 0 or an empty user name\.
* Roles and playbooks \- A variable\, mapping key or option set to null now counts as unset\, instead of failing a step partway through a run or skipping its default\.
* Roles and playbooks \- Removing duplicates now respects letter case\, so values that differ only in case are both kept\, and <code>replication\_failover</code> no longer misses a restore record and lets a resync run during a restore\.
* Snapshot policies \- A <code>schedule</code> that leaves out a field now keeps the policy\'s current value\, and missing or mismatched fields are refused before any write\.
* Terraform \- A comma\-separated <code>qumulo\_terraform\_owned\_areas</code> is now split into names\, so the baseline no longer writes over Terraform\'s areas\, and an unknown name only warns\.
* Terraform \- The inventory plugin\'s <code>owned\_areas</code> now accepts area names with digits\, such as <code>s3</code>\.
* Upgrades \- An upgrade plan that points to an entry missing from <code>qumulo\_upgrade\_images</code> now stops the host at the start of the hop with a clear message\.
* Upgrades \- From Qumulo Core 7\.11\.1\, a container whose upgrades are managed outside the cluster is refused at once\, in check mode too\, instead of waiting until timeout\.
* Waits \- A wait that times out now quotes the last failed read\, not Ansible\'s <code>until</code> expression\, and the upgrade commit wait no longer crashes on an unexpected version answer\.
* Waits \- An <code>api\_host</code> that points at a web server that is not a Qumulo cluster now fails those waits at their timeout rather than at once\.
* Waits \- Waits for a cluster to come up\, for portals to become ACTIVE and on a portal spoke now keep polling while a node restarts behind a gateway\.
* Waits \- Waits for a reboot\, upgrade checks and restore records now stop at once on a read that cannot succeed\, such as a certificate failure\, a 401 or a different cluster\.
* Waits \- Waits now end close to their timeout\, where retries inside each poll could stretch a wait to hours or days past it\.

<a id="known-issues-3"></a>
### Known Issues

* Clone tenant lists \- a cloned share or export\'s <code>tenants</code> list keeps a tenant the inventory declares absent\, even one the target lacks\. Keep that absent entry\, or the baseline refuses the share\.
* Forks \- with fewer forks than hosts\, a queued host\'s wait for its portals in <code>upgrade\.yml</code> or <code>portal\_pair</code>\, which the baseline runs\, can time out early\. Set <code>\-f</code> to the host count or more\.
* Network shapes \- a new STATIC network with no <code>ip\_ranges</code>\, or a HOST network with a <code>netmask</code> and no <code>floating\_ip\_ranges</code>\, fails at the network step\, not before any write\. Give it the ranges\.
* New portal pauses \- a pause soon after another task\'s <code>wait\: false</code> accept\, or after an interrupted accept and pause\, is refused if the link takes over a minute to come up\. Run again once ACTIVE\.
* Portal writes after a lost connection \- after a lost write that did land\, <code>portal\_hub</code> and <code>portal\_spoke</code> stop the run and leave the writes after it unsent\. Run the task again\.
* Rebuild MTU \- a VLAN the replay builds from listings with no <code>mtu</code> comes back without its MTU\, and nothing says so\. Give <code>mtu</code> in each listing of a network on that VLAN\.
* Rebuild connection \- on managed networking or in a replay alone\, some checks run only after the destroy\. Keep <code>qumulo\_allow\_management\_disruption</code> off so the replay stops before cutting itself off\.
* Rebuild interfaces \- on managed networking\, a rebuild to two or more tenants can put a network on no interface\, unchecked\. List it under its tenant with <code>vlan\_id</code>\, or in <code>frontend\_vlans</code>\.
* Rebuild record \- the rebuild\'s capture holds no network or tenant settings\, so a network dropped as drift keeps only its name\. Run <code>capture\.yml</code> on the edge first\, and keep its file\.
* Restored owners \- local users\' and groups\' files replicate by NFS id\, so a restored file finds its owner only by id\. Give users a <code>uid</code> and groups a <code>gid</code>\, and turn on <code>map\_local\_ids\_to\_nfs\_ids</code>\.
* Role wait timeouts \- when <code>portal\_pair\_wait\_timeout</code> or <code>replication\_pair\_wait\_timeout</code> runs out\, the task fails with no message that names the timeout\. Raise the timeout and run again\.
* S3 key rotation \- <code>s3\_access\_key</code> removes a key before it makes the new one\, so clients lose access until they hold the new secret\. Make a second key by hand and move clients to it first\.
* Second clone \- recloning a target 0\.1\.0 cloned is usually refused with <code>holds other host\_vars than this clone writes</code>\. Remove the file and rerun with <code>\-e clone\_edge\_allow\_configured\_target\=true</code>\.
* Second tenant \- creating a second tenant\, or deleting down to one\, rebinds every listener and ends every NFS and replication connection on the cluster\. Make such a change in a maintenance window\.
* Shared controllers \- a host\'s restore directory is owner\-only\, so once one user makes it\, others\' restores and upgrades of that host fail with <code>Could not read</code> or <code>Could not list</code>\. Use one user\.
* Static routes \- creating a tenant\, or binding a network to a tenant\, removes the static routes of every node\, which the collection does not manage\. Add the routes again afterwards\.
* Stopped restores \- if a stopped restore kept its records outside the directories an upgrade scans\, the upgrade takes over its lock with only a warning\. Finish stopped restores before upgrading\.
* Unlicensed edges \- Qumulo Core does not upgrade an edge whose license expired\, or with none 30 days after forming\. First run <code>edge\_license\_complete\.yml</code> with its <code>qumulo\_capacity\.license\_document</code>\.
* Unreachable spokes \- a read\-only drain\, an unpause and some decommissions of a paused portal wait out the whole timeout\. Restore the link\, or lower <code>wait\_timeout</code> or <code>portal\_pair\_wait\_timeout</code>\.
* Wait messages \- a wait that times out unanswered quotes <code>retry limit \(0s\)</code>\, and some give a state read before the host stopped answering as current\. Raise the wait\'s timeout\, not <code>retry\_timeout</code>\.

<a id="new-plugins"></a>
### New Plugins

<a id="filter"></a>
#### Filter

* qumulo\.cluster\.connection\_setting \- A setting of a host\'s connection\, as the module will use it\.
* qumulo\.cluster\.seconds\_since \- The whole seconds from a timestamp to now\.
* qumulo\.cluster\.spoke\_root \- The portal spoke root that a path is\, or lies under\.
* qumulo\.cluster\.stored\_vars \- A host\'s variables as the inventory alone gives them\.

<a id="test"></a>
#### Test

* qumulo\.cluster\.carries\_host\_network \- Whether a network status shows a HOST network on a frontend device\.
* qumulo\.cluster\.polled\_past \- Whether a failed read is one a wait polls past\.

<a id="v0-1-0"></a>
## v0\.1\.0

<a id="release-summary-4"></a>
### Release Summary

0\.1\.0 is the first release of qumulo\.cluster\, an Ansible collection for day\-2 configuration of Qumulo Core clusters\, where you declare shares\, exports\, identity\, portals\, quotas\, snapshot policies\, licensing and monitoring in an inventory and the collection applies them through the REST API\. Its roles also rebuild an unprotected edge\, upgrade a fleet hop by hop\, and pair\, fail over and fail back replication\, and every module supports check mode and\, where it changes a cluster\, diff mode\. It needs Qumulo Core 7\.10\.3 or later and ansible\-core 2\.20 or later\, and was tested on Qumulo Core 7\.10\.3 on single\-node containers\, a single\-node Cloud Native Qumulo cluster in AWS and a four\-node cluster on lab hardware\. It is a pre\-release\, so interfaces may change before 1\.0\.0\, and it is not supported for production use yet\.

<a id="minor-changes-3"></a>
### Minor Changes

* Baseline \- Capture and the baseline read the tenant list\, so the connecting user needs <code>PRIVILEGE\_TENANT\_READ</code> and read access to the network\, shares and exports\.
* Baseline \- It manages tenants through <code>qumulo\_tenants</code>\, and on a cluster with two or more tenants each share\, export and new network must name its tenant\.
* Baseline \- The <code>cluster\_baseline</code> role and <code>baseline\.yml</code> playbook bring a cluster\'s system\, identity\, network\, protocol\, quota and snapshot settings to what the inventory declares\.
* Baseline \- The role checks the whole plan before its first write\, refusing a misspelt key\, invalid tenants\, networks\, VLANs\, shares or exports\, or a change that cuts off the play\.
* Baseline \- <code>qumulo\_capacity</code> applies a license document and capacity clamp\, names the playbook to run for a missing license\, and accepts <code>license\: none</code> for an unlicensed edge\.
* Baseline \- <code>qumulo\_terraform\_owned\_areas</code> names the areas the role leaves to Terraform\, such as tenants and <code>ftp</code>\, and floating addresses by default only on provider\-formed CNQ clusters\.
* Capture\, adopt and clone \- A capture names each S3 secret and keytab to supply\, lists key store keys as left out\, and has <code>leave\_out</code> options for CloudWatch destinations and <code>dns\.fqdn</code>\.
* Capture\, adopt and clone \- A clone copies tenants\, FTP and S3 settings\, buckets and policies\, cipher suites and audit destinations\, and leaves out spoke roots and replication targets\.
* Capture\, adopt and clone \- A clone refuses a target that already holds configuration unless <code>allow\_configured\_target</code> is set\, and refuses entries that conflict with the target\'s inventory\.
* Capture\, adopt and clone \- A cluster without the <code>Default</code> tenant is captured so that a rebuild from the capture reproduces its tenants and factory share and export\.
* Capture\, adopt and clone \- Captures go to a <code>captures</code> directory beside the inventory source\, or to <code>qumulo\_capture\_dir</code>\, with strings tagged <code>\!unsafe</code> so a value that looks like a template never runs\.
* Capture\, adopt and clone \- The <code>capture\.yml</code> playbook writes a cluster\'s configuration as sorted inventory variables\, naming the secrets to supply and what it left out\.
* Capture\, adopt and clone \- The <code>clone\_edge\.yml</code> playbook and <code>clone\_host\_vars</code> module copy one cluster\'s configuration\, not its data\, onto a freshly formed cluster\.
* Capture\, adopt and clone \- With <code>qumulo\_adopt\=true</code> the capture writes the host\'s host\_vars\, leaving out shares\, exports and tenants the inventory declares and refusing conflicting ones\.
* Capture\, adopt and clone \- <code>capture\_info</code> reads back every setting the collection writes\, tenants\, S3\, DNS\, Kerberos\, FTP\, audit destinations and cipher suites included\, as baseline variables\.
* Capture\, adopt and clone \- <code>host\_vars\_text</code> writes variables read from a cluster as a host\_vars file\, with comments naming each secret to supply\.
* Connecting \- A bare IPv6 address works as <code>api\_host</code>\, and a release with a respin letter\, such as 7\.10\.3A\, passes version checks\.
* Connecting \- A cluster that never answers returns <code>cluster\_unanswered\: true</code>\, a file\-permission refusal says the file system denies access\, and quoted URLs drop query strings and user information\.
* Connecting \- Every module accepts Authenticated Users by name or SID\, and File Owner and File Group Owner as <code>internal\:File Owner</code> and <code>internal\:File Group Owner</code>\.
* Connecting \- <code>cluster\_info</code> reads a cluster\'s identity\, version\, license\, capacity and upgrade readiness\, and <code>cluster\_guard</code> stops a play aimed at the wrong cluster\.
* Documentation \- An example inventory for one hub and one edge comments every variable\, and <code>docs/reference/variables\.md</code> describes each one\.
* Documentation \- The documentation is split into tutorials\, how\-to guides\, reference and explanation\, with how\-tos for NFS with Kerberos and for replication failover and failback\.
* Documentation \- The documentation says which addresses to declare for portals\, and how <code>smb\_share</code> evaluates <code>permissions</code> and <code>network\_permissions</code> entries in order\.
* Edge rebuild and cache resize \- A rebuild also refuses\, before the drain\, an inventory the baseline would reject\, unrecoverable snapshot lock keys and clamps the new edge cannot reach\.
* Edge rebuild and cache resize \- A rebuild keeps every replica the inventory declares and holds replication out of the edge\, so the only copy of its data is never overwritten\.
* Edge rebuild and cache resize \- A rebuild recreates tenants and their networks on an edge that forms with no frontend network\, such as one on host\-managed networking\.
* Edge rebuild and cache resize \- The <code>edge\_cache\_resize</code> role and playbook resize an edge\'s cache without a rebuild where they can\, rebuild an edge whose disks cannot grow\, and go on past a failed edge\.
* Edge rebuild and cache resize \- The <code>edge\_rebuild</code> role drains and retires an edge\, forms it again after reinstall\, replays its baseline\, re\-pairs its hub and reports what is left to do\.
* Edge rebuild and cache resize \- The second pass\, <code>edge\_license\_complete\.yml</code>\, applies the license and clamp\, restores held relationships\, recreates replication into the edge and names failed edges\.
* Edge rebuild and cache resize \- <code>edge\_rebuild\_preflight</code> stops a rebuild before the drain when the edge holds state the inventory does not declare or the replay cannot recreate\.
* Edge rebuild and cache resize \- <code>unprotected\_edge\_create</code> forms a single\-node edge from an unconfigured node\, <code>capacity\_clamp</code> sets its clamp\, and <code>edge\_cache\_route</code> picks how to resize its cache\.
* Files\, shares and exports \- Modules manage directories\, quotas\, SMB shares\, NFS exports and their server settings\, and <code>filesystem\_info</code>\, <code>smb\_info</code> and <code>nfs\_info</code> read them back in the same shape\.
* Files\, shares and exports \- <code>file\_acl</code> and <code>qumulo\_file\_acls</code> declare path ACLs\, matching trustees by identity\, SIDs the cluster cannot look up included\.
* Files\, shares and exports \- <code>filesystem\_info</code> takes <code>find\_files</code> to turn paths into file ids and file ids back into paths\.
* Files\, shares and exports \- <code>nfs\_settings</code> refuses to turn NFSv4\.1 on while two exports of one tenant have nested paths\, naming the pair\, as the cluster does\.
* Files\, shares and exports \- <code>smb\_settings</code> and <code>nfs\_settings</code> manage a tenant\'s override with <code>tenant</code>\, and <code>smb\_info</code> and <code>nfs\_info</code> read overrides as <code>tenant\_settings</code>\.
* Files\, shares and exports \- <code>smb\_share</code> and <code>nfs\_export</code> take <code>tenant</code> to manage a share or export in one tenant\, or <code>tenants</code> to apply the same one to several\.
* Identity and access \- <code>access\_token</code> creates\, rotates or revokes a user\'s access tokens\, and writes a new token only to a private file under <code>secret\_destination</code>\.
* Identity and access \- <code>identity\_attributes</code> and <code>qumulo\_identity\_attributes</code> set or remove the home directory of an Active Directory\, LDAP or POSIX identity\.
* Identity and access \- <code>identity\_info</code> lists access tokens\, roles\, user mappings and SAML settings\, and looks up trustees\, their groups and Active Directory objects\.
* Identity and access \- <code>kerberos\_keytab</code> installs a standalone KDC\'s keytab without showing a key\, <code>kerberos\_settings</code> sets <code>use\_alt\_security\_identities\_mapping</code>\, and the baseline applies <code>qumulo\_kerberos</code>\.
* Identity and access \- <code>local\_user</code>\, <code>local\_group</code> and <code>ad\_domain</code> manage local users\, groups and the domain join\, and <code>admin\_password\_rotate\.yml</code> sets <code>admin</code>\'s password to <code>qumulo\_api\_password\_after</code>\.
* Identity and access \- <code>role\_member</code> and <code>identity\_attributes</code> fail rather than report a trustee removed when no Active Directory domain controller can confirm it\.
* Identity and access \- <code>role</code> manages custom roles and their privileges\, and <code>role\_member</code> manages their members\, saying plainly when a role or trustee does not exist\.
* Identity and access \- <code>saml\_settings</code> sets up SAML single sign\-on\, and the baseline applies <code>qumulo\_saml</code> after the domain join\.
* Identity and access \- <code>user\_defined\_mappings</code> sets the Active Directory to LDAP user mappings\, and <code>auth\_cache\_clear</code> clears the identity cache\, which the baseline does after a mapping or home directory changes\.
* Inventory \- The <code>terraform</code> inventory plugin reads a Terraform root\'s <code>qumulo\_ansible\_inventory</code> output into hosts with their UUID\, ownership\, portal and replication addresses\.
* Inventory \- The plugin resolves a multi\-AZ AWS cluster\'s <code>load\_balancer\_name</code> into <code>qumulo\_portal\_hosts</code> and <code>qumulo\_replication\_address</code>\.
* Inventory \- The roles keep each host\'s records and secrets in an artifact directory beside the inventory source that defines the host\, which the <code>artifact\_dir</code> filter gives\.
* Licensing \- The collection is MIT licensed\, except the <code>terraform</code> inventory plugin\, the <code>replication\_restore\_lock</code> action plugin and the filter plugins\, which are GPL\-3\.0\-or\-later\.
* Licensing\, monitoring and Nexus \- The Nexus modules mint join keys and retire clusters with an optional Nexus user\'s API token\, <code>nexus\_api\_token</code>\.
* Licensing\, monitoring and Nexus \- <code>license</code> applies the license file Nexus issued for the cluster\'s UUID through the cluster alone\, and reports whether a cap waits for formation\.
* Licensing\, monitoring and Nexus \- <code>monitoring\_settings</code> and <code>nexus\_connection</code> restore cloud monitoring and the Nexus connection\, and <code>monitoring\_info</code> reads them back\.
* Licensing\, monitoring and Nexus \- <code>nexus\_registration</code> registers a cluster with Nexus\, retrying brief gateway failures until <code>retry\_timeout</code>\, and <code>nexus\_cluster</code> retires an old UUID\.
* Network\, DNS and tenants \- Tenant changes on a cloud cluster are refused with a clear message\, and <code>qumulo\_cluster\_kind\: baremetal</code> marks an on\-premises cluster\.
* Network\, DNS and tenants \- The baseline applies DNS lookup overrides\, and clears the DNS cache when the DNS servers change\.
* Network\, DNS and tenants \- <code>authoritative\_dns</code> runs the cluster\'s authoritative DNS server with its name\, allowed clients and cache time\, and the baseline applies <code>qumulo\_authoritative\_dns</code>\.
* Network\, DNS and tenants \- <code>dns\_settings</code> sets DNS servers and search domains\, <code>dns\_lookup\_overrides</code> manages the cluster\'s own hosts table\, and <code>dns\_cache\_clear</code> clears its DNS cache\.
* Network\, DNS and tenants \- <code>network\_config</code> manages the network document and refuses a write that would cut the play off from the management network unless <code>allow\_management\_disruption</code> is given\.
* Network\, DNS and tenants \- <code>network\_config</code> refuses two default gateways of one IP version on static networks\, and warns that binding a network to another tenant removes static routes\.
* Network\, DNS and tenants \- <code>network\_config</code> takes a <code>tenant</code> for each frontend network\, and refuses a network with no tenant on a multi\-tenant cluster or two tenants on one interface or VLAN\.
* Network\, DNS and tenants \- <code>network\_info</code> reads the network document\, interfaces\, DNS settings\, network status and each network\'s tenant\, and resolves names through the cluster\.
* Network\, DNS and tenants \- <code>tenant</code> refuses a change that would cut off the play\'s connection\, delete the last tenant\, or strand networks\, shares or exports\, and <code>tenant\_info</code> reads tenants\.
* Planning modules \- <code>tenancy\_plan</code>\, <code>upgrade\_plan</code>\, <code>upgrade\_report</code>\, <code>replication\_pair\_plan</code>\, <code>replication\_failover\_plan</code> and <code>replication\_restore\_step</code> plan for the roles\.
* Portals \- <code>portal\_eviction\_settings</code> sets the free\-capacity threshold at which a cluster evicts cached spoke data\.
* Portals \- <code>portal\_spoke</code>\, <code>portal\_hub</code> and <code>portal\_info</code> and the <code>portal\_pair</code> role pair a spoke with a hub and decommission the pairing safely\.
* Replication \- The <code>replication\_failover\.yml</code> playbook fails relationships over\, reverses them and fails them back\, and <code>\-\-check</code> lists the steps left\.
* Replication \- The <code>replication\_pair</code> role creates or removes a relationship between two clusters and reports every blocker on both sides before any write\.
* Replication \- The baseline declares <code>qumulo\_replication\_relationships</code>\, and <code>cluster\_baseline\_replication\_on\_held\: report</code> reports a held relationship instead of failing\.
* Replication \- <code>replication\_info</code> reads relationships as source and target in one shape\, or one relationship by <code>relationship\_id</code> and <code>side</code>\.
* Replication \- <code>replication\_relationship</code> creates a relationship on its source\, and <code>replication\_target</code> authorizes it on its target unless the target address\'s tenant has replication off\.
* Replication \- <code>replication\_restore\.yml</code> and the <code>replication\_pair</code> entry point <code>restore</code> rebuild a lost edge\'s data from its replicas\, one restore per edge at a time\.
* Replication \- <code>replication\_restore\_lock</code> holds the lock on an edge\'s restore\, and <code>replication\_restore\_info</code> lists restore records and locks\.
* Replication \- <code>replication\_reverse</code> sends one failover step and refuses a reconnect that would discard writes on the target unless <code>allow\_data\_loss</code> is set\.
* S3 and FTP \- The baseline applies S3 settings\, buckets\, bucket policies and access keys\, writing each new key\'s secret to a file in <code>cluster\_baseline\_artifact\_dir</code>\.
* S3 and FTP \- <code>ftp\_settings</code> and <code>ftp\_info</code> manage and read the FTP server\, and the baseline applies <code>qumulo\_ftp\_settings</code>\.
* S3 and FTP \- <code>s3\_access\_key</code> creates and removes S3 access keys and writes each new secret to an owner\-only file in <code>secret\_destination</code>\.
* S3 and FTP \- <code>s3\_settings</code>\, <code>s3\_bucket</code>\, <code>s3\_bucket\_policy</code> and <code>s3\_info</code> manage the S3 server\, buckets with versioning and object lock\, and bucket policies\.
* Snapshots \- <code>qumulo\_allow\_deferred\_policy\_lock\_keys</code> lets the baseline apply a policy whose key is not yet registered\.
* Snapshots \- <code>security\_key</code> manages the file system key store\, and <code>snapshot\_lock</code> locks and unlocks a snapshot with one of its keys\, using <code>openssl</code> on the controller to unlock\.
* Snapshots \- <code>snapshot\_policy</code> manages snapshot policies\, and <code>snapshot</code> takes an on\-demand snapshot with an optional name and expiry that <code>reuse\_existing</code> returns again on a rerun\.
* Snapshots \- <code>snapshot\_policy</code> takes <code>lock\_key</code> to lock every snapshot it takes\, the baseline sets it per policy\, and <code>snapshot\_info</code> lists key store keys in <code>security\_keys</code>\.
* System settings \- <code>audit\_destination</code> creates\, changes or deletes an audit log destination by name\.
* System settings \- <code>cluster\_settings</code>\, <code>time\_settings</code>\, <code>ssl\_certificate</code> and <code>ssl\_ciphers</code> set the cluster\'s name\, time source\, TLS certificate and TLS 1\.2 and 1\.3 cipher suites\.
* System settings \- <code>encryption\_key\_rotation</code> rotates the at\-rest encryption key once it is older than <code>max\_age\_days</code>\, or to a given KMS <code>key\_id</code>\.
* System settings \- <code>filesystem\_settings</code> and <code>qumulo\_filesystem\_settings</code> set the permissions mode\, access time updates and change notification\.
* System settings \- <code>web\_ui\_settings</code> sets the Web UI login banner and inactivity timeout\, and the baseline applies <code>qumulo\_web\_ui\_settings</code>\.
* Upgrades \- The <code>upgrade\.yml</code> playbook and <code>cluster\_upgrade</code> role plan every hop to each <code>qumulo\_upgrade\_target</code> first\, commit in portal order and hold back a failed cluster and those after it\.
* Upgrades \- The <code>upgrade</code> module moves one cluster up one release\, picks up where a rerun finds it\, and refuses downgrades and degraded clusters\.

<a id="deprecated-features"></a>
### Deprecated Features

* network\_config \- the <code>tenant\_id</code> suboption of <code>frontend\_networks</code> is deprecated for removal in 0\.3\.0\. Name the tenant with <code>tenant</code>\.
* smb\_share\, nfs\_export \- the <code>tenant\_id</code> option and result field\, also in <code>smb\_info</code> and <code>nfs\_info</code>\, are deprecated for removal in 0\.3\.0\. Name the tenant with <code>tenant</code>\, or <code>tenants</code> for several\.

<a id="known-issues-4"></a>
### Known Issues

* Certificates \- a null\, empty or misspelt <code>qumulo\_validate\_certs</code> turns certificate verification off for portal\, replication and rebuild connections\. Upgrade to 0\.2\.0\.
* Edge rebuilds \- some inventory mistakes\, and a replay that reads the new edge\'s network too soon\, stop a rebuild only after the old edge is destroyed\. Upgrade to 0\.2\.0\.
* Node restarts \- a gateway\'s 404 while a node restarts reads as a missing object\, so a module can create an object that already exists\. Upgrade to 0\.2\.0\.
* Passwords \- with <code>expected\_cluster\_uuid</code> set\, a repeat login can send the password to a cluster that is not the expected one\. Upgrade to 0\.2\.0\.
* Restores \- an upgrade can miss a running restore\, and <code>replication\_failover</code> can miss a restore record and let a resync run during a restore\. Upgrade to 0\.2\.0\.

<a id="new-plugins-1"></a>
### New Plugins

<a id="filter-1"></a>
#### Filter

* qumulo\.cluster\.artifact\_dir \- Where the collection\'s roles keep a host\'s records and secrets\.
* qumulo\.cluster\.host\_vars\_duplicates \- A host\_vars file\'s variables without the shares and exports the inventory already declares\.
* qumulo\.cluster\.item\_areas \- The keys inside list items that put a declared variable in an area\.
* qumulo\.cluster\.policy\_lock\_keys \- What the cluster\_baseline role applies of the snapshot policies\, given the key store\.
* qumulo\.cluster\.redact\_images \- An upgrade images list without the secret parts of its URLs\.
* qumulo\.cluster\.restore\_key\_hash \- The digest that names a relationship\'s restore record and restore stamp\.
* qumulo\.cluster\.restore\_report\_claims \- The rebuild report\'s claim on a host\'s relationships\, read on the controller\.
* qumulo\.cluster\.tenancy\_first\_pass \- What the edge\_rebuild replay declares in its tenant 1 pass\, before the baseline\.
* qumulo\.cluster\.tenancy\_status\_due \- Whether the cluster\_baseline role\'s step 2 reads the cluster\'s network status\.
* qumulo\.cluster\.url\_secret \- The secret parts of an upgrade image\'s URL\.
* qumulo\.cluster\.warn \- Show a text as a warning of the task that renders it\.

<a id="inventory"></a>
#### Inventory

* qumulo\.cluster\.terraform \- Qumulo clusters from a Terraform root\'s qumulo\_ansible\_inventory output\.

<a id="new-modules-1"></a>
### New Modules

* qumulo\.cluster\.access\_token \- Manage the access tokens of a user on a Qumulo cluster\.
* qumulo\.cluster\.ad\_domain \- Join a Qumulo cluster to an Active Directory domain\, or leave it\.
* qumulo\.cluster\.audit\_destination \- Manage a Qumulo cluster\'s audit log destination\.
* qumulo\.cluster\.auth\_cache\_clear \- Clear a Qumulo cluster\'s cache of identities and group memberships\.
* qumulo\.cluster\.authoritative\_dns \- Manage the DNS server a Qumulo cluster runs for its own name\.
* qumulo\.cluster\.capacity\_clamp \- Set a Qumulo cluster\'s capacity clamp\, writing only when it must change\.
* qumulo\.cluster\.capture\_info \- Read a Qumulo cluster\'s configuration as the inventory variables that declare it\.
* qumulo\.cluster\.clone\_host\_vars \- Derive a fresh Qumulo cluster\'s host\_vars from another cluster\'s capture\.
* qumulo\.cluster\.cluster\_guard \- Check that a Qumulo cluster is the one a play expects\, and wait until it is ready\.
* qumulo\.cluster\.cluster\_info \- Read a Qumulo cluster\'s identity\, version\, license\, capacity and product type\.
* qumulo\.cluster\.cluster\_settings \- Manage a Qumulo cluster\'s name\.
* qumulo\.cluster\.directory \- Make sure a directory exists on a Qumulo cluster\, with its mode\, owner and group\.
* qumulo\.cluster\.directory\_quota \- Manage the hard capacity quota of a directory on a Qumulo cluster\.
* qumulo\.cluster\.dns\_cache\_clear \- Clear a Qumulo cluster\'s DNS cache\.
* qumulo\.cluster\.dns\_lookup\_overrides \- Manage the names a Qumulo cluster resolves without asking DNS\.
* qumulo\.cluster\.dns\_settings \- Manage the DNS servers and search domains a Qumulo cluster resolves names with\.
* qumulo\.cluster\.edge\_cache\_route \- Choose how to bring a Qumulo edge\'s cache to a target size\.
* qumulo\.cluster\.edge\_rebuild\_preflight \- Check that a Qumulo edge\'s live state can be replayed from its inventory before a rebuild destroys it\.
* qumulo\.cluster\.encryption\_key\_rotation \- Rotate a Qumulo cluster\'s at\-rest encryption key once it is older than a given age\.
* qumulo\.cluster\.file\_acl \- Declare the access control list of a file or directory on a Qumulo cluster\.
* qumulo\.cluster\.filesystem\_info \- Read a Qumulo cluster\'s file system capacity\, root directory and quotas\.
* qumulo\.cluster\.filesystem\_settings \- Manage a Qumulo cluster\'s file system settings\.
* qumulo\.cluster\.ftp\_info \- Read a Qumulo cluster\'s FTP settings and each node\'s FTP server status\.
* qumulo\.cluster\.ftp\_settings \- Manage a Qumulo cluster\'s FTP server settings\.
* qumulo\.cluster\.host\_vars\_text \- Write variables read from a Qumulo cluster as a host\_vars file Ansible never templates\.
* qumulo\.cluster\.identity\_attributes \- Manage the home directory a Qumulo cluster gives an Active Directory\, LDAP or POSIX identity\.
* qumulo\.cluster\.identity\_info \- Read a Qumulo cluster\'s local users and groups\, roles\, directory services and sign\-in settings\.
* qumulo\.cluster\.kerberos\_keytab \- Install\, replace or delete a Qumulo cluster\'s Kerberos keytab\.
* qumulo\.cluster\.kerberos\_settings \- Manage a Qumulo cluster\'s Kerberos settings\.
* qumulo\.cluster\.license \- Make sure a Qumulo cluster holds a license for its current UUID\.
* qumulo\.cluster\.local\_group \- Manage a Qumulo cluster\'s local group and its members\.
* qumulo\.cluster\.local\_user \- Manage a Qumulo cluster\'s local user\.
* qumulo\.cluster\.monitoring\_info \- Read a Qumulo cluster\'s monitoring\, Nexus\, audit and encryption settings and status\.
* qumulo\.cluster\.monitoring\_settings \- Manage a Qumulo cluster\'s cloud monitoring settings\.
* qumulo\.cluster\.network\_config \- Manage a Qumulo cluster\'s network document\.
* qumulo\.cluster\.network\_info \- Read a Qumulo cluster\'s network and name resolution settings\.
* qumulo\.cluster\.nexus\_cluster \- Retire a cluster in Qumulo\'s Nexus service\.
* qumulo\.cluster\.nexus\_connection \- Manage a Qumulo cluster\'s connection to Qumulo\'s Nexus service\.
* qumulo\.cluster\.nexus\_registration \- Register a Qumulo cluster with Qumulo\'s Nexus service\.
* qumulo\.cluster\.nfs\_export \- Manage an NFS export on a Qumulo cluster\.
* qumulo\.cluster\.nfs\_info \- Read a Qumulo cluster\'s NFS exports and NFS server settings\.
* qumulo\.cluster\.nfs\_settings \- Manage a Qumulo cluster\'s NFS server settings\.
* qumulo\.cluster\.portal\_eviction\_settings \- Manage the free\-capacity threshold at which a cluster evicts cached spoke data\.
* qumulo\.cluster\.portal\_hub \- Accept a spoke\'s portal proposal on the hub\, set its type and roots\, or delete it\.
* qumulo\.cluster\.portal\_info \- Read a Qumulo cluster\'s spoke and hub portals\, its eviction threshold and its cache size\.
* qumulo\.cluster\.portal\_spoke \- Propose a spoke portal to a hub cluster\, or delete it\.
* qumulo\.cluster\.replication\_failover\_plan \- Choose the next step of a replication failover\, resync or failback\, from fresh reads of both clusters\.
* qumulo\.cluster\.replication\_info \- Read a Qumulo cluster\'s replication relationships\, as source\, as target and to object storage\.
* qumulo\.cluster\.replication\_pair\_plan \- Join the source\'s and the target\'s check passes of a replication relationship into one decision\.
* qumulo\.cluster\.replication\_relationship \- Declare a replication relationship on its source cluster\, or delete the source\'s records of it\.
* qumulo\.cluster\.replication\_restore\_info \- List the restore records and restore locks left on the controller\, with their age\.
* qumulo\.cluster\.replication\_restore\_lock \- Hold the controller\'s lock on an edge\'s restore\, so one restore runs per edge at a time\.
* qumulo\.cluster\.replication\_restore\_step \- Choose the next step of a rebuilt source\'s restore from its replica\, from fresh reads of both clusters\.
* qumulo\.cluster\.replication\_reverse \- Make a replication target writable\, reverse a relationship\, or reconnect it\, by its id\.
* qumulo\.cluster\.replication\_target \- Authorize a replication relationship on its target cluster\, or delete the target\'s records of it\.
* qumulo\.cluster\.role \- Manage a custom Qumulo role and its privileges\.
* qumulo\.cluster\.role\_member \- Manage the members of a Qumulo role\.
* qumulo\.cluster\.s3\_access\_key \- Manage the S3 access keys of a user on a Qumulo cluster\.
* qumulo\.cluster\.s3\_bucket \- Manage an S3 bucket on a Qumulo cluster\.
* qumulo\.cluster\.s3\_bucket\_policy \- Manage the policy of an S3 bucket on a Qumulo cluster\.
* qumulo\.cluster\.s3\_info \- Read a Qumulo cluster\'s S3 settings\, buckets\, bucket policies and access keys\.
* qumulo\.cluster\.s3\_settings \- Manage a Qumulo cluster\'s S3 server settings\.
* qumulo\.cluster\.saml\_settings \- Manage a Qumulo cluster\'s SAML single sign\-on settings\.
* qumulo\.cluster\.security\_key \- Manage a key that locks snapshots in a Qumulo cluster\'s file system key store\.
* qumulo\.cluster\.smb\_info \- Read a Qumulo cluster\'s SMB shares\, SMB server settings and open SMB sessions\.
* qumulo\.cluster\.smb\_settings \- Manage a Qumulo cluster\'s SMB server settings\.
* qumulo\.cluster\.smb\_share \- Manage an SMB share on a Qumulo cluster\.
* qumulo\.cluster\.snapshot \- Take a snapshot of a directory on a Qumulo cluster\.
* qumulo\.cluster\.snapshot\_info \- Read a Qumulo cluster\'s snapshots\, snapshot policies\, snapshot capacity and lock keys\.
* qumulo\.cluster\.snapshot\_lock \- Lock or unlock a snapshot on a Qumulo cluster with a key from its key store\.
* qumulo\.cluster\.snapshot\_policy \- Manage a snapshot policy on a Qumulo cluster\.
* qumulo\.cluster\.ssl\_certificate \- Install the TLS certificate a Qumulo cluster serves\.
* qumulo\.cluster\.ssl\_ciphers \- Manage the TLS cipher suites a Qumulo cluster accepts\.
* qumulo\.cluster\.tenancy\_plan \- Check a cluster\'s tenants\, networks\, shares and exports before the baseline writes any of them\.
* qumulo\.cluster\.tenant \- Manage a Qumulo cluster\'s network tenant\.
* qumulo\.cluster\.tenant\_info \- Read a Qumulo cluster\'s network tenants\.
* qumulo\.cluster\.time\_settings \- Manage where a Qumulo cluster gets its time\.
* qumulo\.cluster\.unprotected\_edge\_create \- Form a single\-node unprotected edge from an unconfigured Qumulo node\.
* qumulo\.cluster\.upgrade \- Upgrade a Qumulo cluster by one hop\, from verify to its reboots\.
* qumulo\.cluster\.upgrade\_plan \- Plan a fleet\'s Qumulo Core upgrade\, hop by hop\, before anything is sent\.
* qumulo\.cluster\.upgrade\_report \- Turn one hop\'s upgrade results into the hop\'s report\.
* qumulo\.cluster\.user\_defined\_mappings \- Manage which Active Directory users a Qumulo cluster maps to which LDAP users\.
* qumulo\.cluster\.web\_ui\_settings \- Manage a Qumulo cluster\'s Web UI login banner and inactivity timeout\.

<a id="new-roles"></a>
### New Roles

* qumulo\.cluster\.cluster\_baseline \- Bring a Qumulo cluster to the baseline its inventory declares\.
* qumulo\.cluster\.cluster\_upgrade \- Upgrade a fleet of Qumulo clusters hop by hop\, in the order the upgrade plan gives\.
* qumulo\.cluster\.edge\_cache\_resize \- Bring a Qumulo edge\'s cache to a target size\, by the least disruptive route\.
* qumulo\.cluster\.edge\_rebuild \- Rebuild a Qumulo unprotected edge\, draining it first\, and bring the new edge back to its baseline\.
* qumulo\.cluster\.portal\_pair \- Pair a spoke cluster with a hub cluster through a portal\, or drain and decommission the pairing\.
* qumulo\.cluster\.replication\_failover \- Fail a replication relationship over to its target\, copy the target\'s writes back\, or fail it back\.
* qumulo\.cluster\.replication\_pair \- Declare a replication relationship between two clusters\, or remove it\, refusing before any write\.
