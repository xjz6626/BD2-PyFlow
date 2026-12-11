
Ç
inventory-client.proto	proto.net"·

CharDBInfo
inven_index (

id (

hp (
level (

costume_id (
exp (
use_costume (
talent_level (

talent_exp	 (
solidarity_reward
 (
expiry_time (:
pictorialbook_info (2.proto.net.PictorialBookDBInfo!
connect_potential_costume ("
CharInfoRequest
seq ("b
CharInfoResponse(
	char_info (2.proto.net.CharDBInfo$
field_char_control_deck_type ("¦
CostumeDBInfo
inven_index (

id (
level (
use_char (:
pictorialbook_info (2.proto.net.PictorialBookDBInfo
sort_id (
use_my_room_count (
potential_id (
	design_id	 (
burst_level
 (
potential_lock_id (

time_value ("!
CostumeInfoRequest
seq ("E
CostumeInfoResponse.
costume_info (2.proto.net.CostumeDBInfo"Í
EquipBaseInfo

id (
level (/
main_option (2.proto.net.EquipOptionInfo.

sub_option (2.proto.net.EquipOptionInfo2
private_option (2.proto.net.EquipOptionInfo
rank ("5
EquipBreakRequest
seq (
inven_index ("O
EquipBreakResponse9
reward_info_bundle (2.proto.net.RewardDBInfoBundle"â
EquipDBInfo
inven_index (
use_char (
	keep_flag (
	lock_flag (+
	base_info (2.proto.net.EquipBaseInfo:
pictorialbook_info (2.proto.net.PictorialBookDBInfo
sort_id (
mark (	"
EquipInfoRequest
seq ("z
EquipInfoResponse*

equip_info (2.proto.net.EquipDBInfo9
equip_option_re_roll_info (2.proto.net.EquipDBInfo"G
EquipLockRequest
seq (
inven_index (
	lock_flag ("
EquipLockResponse"/
EquipOptionInfo
group_id (

id ("g
FishingFishDBInfo
inven_index (

id (
size (

time_value (
is_lock ("Í
ItemAutoExchangeInfo
original_item_type (
original_item_id (
original_item_count (
exchange_item_type (
exchange_item_id (
exchange_item_count (
sort_id ("Š
ItemAutoUpgradeInfo
inven_index (
	item_type (
item_id (
before_level (
after_level (
sort_id ("æ

ItemDBInfo
inven_index (

id (
type (
count (
	keep_flag (

time_value (:
pictorialbook_info (2.proto.net.PictorialBookDBInfo
expiry_time (
sort_id	 (
	use_count
 ("
ItemInfoRequest
seq ("<
ItemInfoResponse(
	item_info (2.proto.net.ItemDBInfo"6
ItemLockInfo
inven_index (
	keep_flag ("O
ItemLockRequest
seq (/
item_lock_info (2.proto.net.ItemLockInfo"
ItemLockResponse"o
MyRoomTrophyDBInfo
inven_index (

id (
contents_type (
season (
	use_count ("3
PictorialBookDBInfo

id (
group_id ("F
RewardDBInfo
item_id (
	item_type (

item_count ("Ç
RewardDBInfoBundle(
	item_info (2.proto.net.ItemDBInfo(
	char_info (2.proto.net.CharDBInfo.
costume_info (2.proto.net.CostumeDBInfo*

equip_info (2.proto.net.EquipDBInfo:
my_room_trophy_info (2.proto.net.MyRoomTrophyDBInfo-
view_item_info (2.proto.net.ItemDBInfo1
original_item_info (2.proto.net.ItemDBInfo@
item_auto_exchange_info (2.proto.net.ItemAutoExchangeInfo>
item_auto_upgrade_info	 (2.proto.net.ItemAutoUpgradeInfo0
repaid_currency
 (2.proto.net.RewardDBInfo/
	fish_info (2.proto.net.FishingFishDBInfobproto3