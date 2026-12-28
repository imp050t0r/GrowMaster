from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.south_asian_market import CROP_NAMES


class Farm(Base):
    __tablename__ = "farms"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    target_market: Mapped[str | None] = mapped_column(String(30), nullable=True)

    beds: Mapped[list["Bed"]] = relationship(back_populates="farm")
    tasks: Mapped[list["Task"]] = relationship(back_populates="farm")
    harvests: Mapped[list["Harvest"]] = relationship(back_populates="farm")
    costs: Mapped[list["Cost"]] = relationship(back_populates="farm")
    sales: Mapped[list["Sale"]] = relationship(back_populates="farm")
    customers: Mapped[list["Customer"]] = relationship(back_populates="farm")
    orders: Mapped[list["Order"]] = relationship(back_populates="farm")
    order_payments: Mapped[list["OrderPayment"]] = relationship(back_populates="farm")
    crop_plans: Mapped[list["CropPlan"]] = relationship(back_populates="farm")
    sales_settings: Mapped["SalesSettings | None"] = relationship(back_populates="farm")
    retail_sales: Mapped[list["RetailSale"]] = relationship(back_populates="farm")
    retail_returns: Mapped[list["RetailReturn"]] = relationship(back_populates="farm")
    invoice_profile: Mapped["InvoiceProfile | None"] = relationship(back_populates="farm")
    invoices: Mapped[list["Invoice"]] = relationship(back_populates="farm")
    credit_notes: Mapped[list["CreditNote"]] = relationship(back_populates="farm")
    refunds: Mapped[list["Refund"]] = relationship(back_populates="farm")
    product_prices: Mapped[list["ProductPrice"]] = relationship(back_populates="farm")
    day_closes: Mapped[list["DayClose"]] = relationship(back_populates="farm")
    suppliers: Mapped[list["Supplier"]] = relationship(back_populates="farm")
    supply_items: Mapped[list["SupplyItem"]] = relationship(back_populates="farm")
    purchase_orders: Mapped[list["PurchaseOrder"]] = relationship(back_populates="farm")
    supply_usages: Mapped[list["SupplyUsage"]] = relationship(back_populates="farm")
    supplier_payments: Mapped[list["SupplierPayment"]] = relationship(
        back_populates="farm"
    )
    workers: Mapped[list["Worker"]] = relationship(back_populates="farm")
    labor_entries: Mapped[list["LaborEntry"]] = relationship(back_populates="farm")
    farm_expenses: Mapped[list["FarmExpense"]] = relationship(back_populates="farm")
    inventory_write_offs: Mapped[list["InventoryWriteOff"]] = relationship(back_populates="farm")


class IrrigationValveZone(Base):
    """Permanent physical OpenSprinkler valve; independent of crop rotation."""
    __tablename__ = "irrigation_valve_zones"
    __table_args__ = (
        UniqueConstraint("farm_id", "controller_id", "station_number", name="uq_irrigation_physical_valve"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    controller_id: Mapped[str] = mapped_column(String(80))
    station_number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)


class IrrigationValveBed(Base):
    """One permanent valve assignment per bed, including grouped beds."""
    __tablename__ = "irrigation_valve_beds"
    __table_args__ = (UniqueConstraint("bed_id", name="uq_irrigation_bed_single_valve"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("irrigation_valve_zones.id", ondelete="RESTRICT"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"))


class IrrigationCropProfile(Base):
    __tablename__ = "irrigation_crop_profiles"
    __table_args__ = (UniqueConstraint("farm_id", "crop_id", name="uq_irrigation_crop"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="CASCADE"))
    parameters: Mapped[str] = mapped_column(Text)


class IrrigationStationMapping(Base):
    """Station assignment saved before a complete irrigation profile exists."""
    __tablename__ = "irrigation_station_mappings"
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"), primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    station_entity: Mapped[str] = mapped_column(String(150))


class IrrigationSmartMapping(Base):
    """Sensor assignment alone does not constitute an irrigation profile."""
    __tablename__ = "irrigation_smart_mappings"
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"), primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    sensor_entity: Mapped[str] = mapped_column(String(150))


class IrrigationHydraulics(Base):
    """Pump capacity, pipe types and the pipes on each bed (one record per farm)."""
    __tablename__ = "irrigation_hydraulics"
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), primary_key=True)
    parameters: Mapped[str] = mapped_column(Text)


class IrrigationBedProfile(Base):
    __tablename__ = "irrigation_bed_profiles"
    __table_args__ = (UniqueConstraint("farm_id", "bed_id", name="uq_irrigation_bed"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"))
    parameters: Mapped[str] = mapped_column(Text)


class IrrigationDailyReport(Base):
    __tablename__ = "irrigation_daily_reports"
    __table_args__ = (UniqueConstraint("farm_id", "bed_id", "day", name="uq_irrigation_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    report: Mapped[str] = mapped_column(Text)


class IrrigationWaterLedger(Base):
    __tablename__ = "irrigation_water_ledger"
    __table_args__ = (UniqueConstraint("farm_id", "bed_id", "day", name="uq_irrigation_water_ledger_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    opening_depletion_mm: Mapped[float] = mapped_column(Float)
    etc_mm: Mapped[float] = mapped_column(Float)
    effective_rain_mm: Mapped[float] = mapped_column(Float)
    applied_irrigation_mm: Mapped[float] = mapped_column(Float)
    closing_depletion_mm: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class IrrigationSensorGroup(Base):
    __tablename__ = "irrigation_sensor_groups"
    __table_args__ = (UniqueConstraint("farm_id", "group_number", name="uq_irrigation_sensor_group"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    group_number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[str | None] = mapped_column(String(150), nullable=True)


class Crop(Base):
    __tablename__ = "crops"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    family: Mapped[str] = mapped_column(String(120), index=True)
    category: Mapped[str] = mapped_column(String(120))

    varieties: Mapped[list["Variety"]] = relationship(
        back_populates="crop", cascade="all, delete-orphan"
    )
    product_prices: Mapped[list["ProductPrice"]] = relationship(back_populates="crop")

    @property
    def market_names(self) -> dict | None:
        return CROP_NAMES.get(self.name)


class Variety(Base):
    __tablename__ = "varieties"

    id: Mapped[int] = mapped_column(primary_key=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    agronomic_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    days_to_harvest: Mapped[int]
    days_spring: Mapped[int] = mapped_column(Integer)
    days_summer: Mapped[int] = mapped_column(Integer)
    days_autumn: Mapped[int] = mapped_column(Integer)
    days_winter: Mapped[int] = mapped_column(Integer)
    composition: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    seed_forms: Mapped[str | None] = mapped_column(String(240), nullable=True)
    traits: Mapped[str | None] = mapped_column(Text, nullable=True)
    slovenia_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    days_baby: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seed_rate_g_m2: Mapped[float | None] = mapped_column(Float, nullable=True)
    seed_spacing_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    row_spacing_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    planting_method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    outdoor_months: Mapped[str | None] = mapped_column(String(40), nullable=True)
    protected_months: Mapped[str | None] = mapped_column(String(40), nullable=True)
    heat_tolerance: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cold_tolerance: Mapped[str | None] = mapped_column(String(20), nullable=True)
    planting_calendar_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    succession_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    calendar_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    cultivation_methods: Mapped[str | None] = mapped_column(String(60), nullable=True)
    harvest_methods: Mapped[str | None] = mapped_column(String(160), nullable=True)
    nursery_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direct_sow_extra_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_outer_leaf: Mapped[int | None] = mapped_column(Integer, nullable=True)
    regrowth_interval_min_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    regrowth_interval_max_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_regrowth_cuts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_green_harvest: Mapped[int | None] = mapped_column(Integer, nullable=True)
    harvest_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    harvest_duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    harvest_profile_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    harvest_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    crop: Mapped[Crop] = relationship(back_populates="varieties")


class Bed(Base):
    __tablename__ = "beds"
    __table_args__ = (UniqueConstraint("farm_id", "name", name="uq_bed_farm_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(40), index=True)
    gerk_pid: Mapped[str | None] = mapped_column(String(30), nullable=True)
    width_m: Mapped[float] = mapped_column(Float)
    length_m: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(30), default="empty")
    last_crop_family: Mapped[str | None] = mapped_column(String(120), nullable=True)
    location: Mapped[str | None] = mapped_column(String(20), nullable=True)  # outdoor, protected or unknown

    farm: Mapped[Farm] = relationship(back_populates="beds")
    plantings: Mapped[list["Planting"]] = relationship(back_populates="bed")
    tasks: Mapped[list["Task"]] = relationship(back_populates="bed")
    harvests: Mapped[list["Harvest"]] = relationship(back_populates="bed")
    costs: Mapped[list["Cost"]] = relationship(back_populates="bed")
    crop_plans: Mapped[list["CropPlan"]] = relationship(back_populates="bed")
    supply_usages: Mapped[list["SupplyUsage"]] = relationship(back_populates="bed")
    labor_entries: Mapped[list["LaborEntry"]] = relationship(back_populates="bed")

    @property
    def area_m2(self) -> float:
        return round(self.width_m * self.length_m, 2)


class BedPastCrop(Base):
    """Remembered crop from before GrowMaster; used only for rotation."""
    __tablename__ = "bed_past_crops"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="CASCADE"), index=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="CASCADE"))
    ended_on: Mapped[date] = mapped_column(Date)

    crop: Mapped[Crop] = relationship()


class Planting(Base):
    expected_bed_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    dynamic_dtm_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dynamic_dtm_confidence: Mapped[str | None] = mapped_column(String(20), nullable=True)
    predicted_harvest_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    predicted_harvest_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    dynamic_dtm_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    dynamic_dtm_initial_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)

    __tablename__ = "plantings"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"))
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="RESTRICT"))
    variety_id: Mapped[int] = mapped_column(ForeignKey("varieties.id", ondelete="RESTRICT"))
    sowing_date: Mapped[date] = mapped_column(Date)
    expected_harvest_date: Mapped[date] = mapped_column(Date)
    completed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)
    rotation_override: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    bed: Mapped[Bed] = relationship(back_populates="plantings")
    crop: Mapped[Crop] = relationship()
    variety: Mapped[Variety] = relationship()
    tasks: Mapped[list["Task"]] = relationship(back_populates="planting")
    harvests: Mapped[list["Harvest"]] = relationship(back_populates="planting")
    costs: Mapped[list["Cost"]] = relationship(back_populates="planting")
    supply_usages: Mapped[list["SupplyUsage"]] = relationship(
        back_populates="planting"
    )
    labor_entries: Mapped[list["LaborEntry"]] = relationship(
        back_populates="planting"
    )


class Harvest(Base):
    __tablename__ = "harvests"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    planting_id: Mapped[int] = mapped_column(ForeignKey("plantings.id", ondelete="RESTRICT"), index=True)
    harvest_date: Mapped[date] = mapped_column(Date, index=True)
    quantity_kg: Mapped[float] = mapped_column(Float)
    quality: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="harvests")
    bed: Mapped[Bed] = relationship(back_populates="harvests")
    planting: Mapped[Planting] = relationship(back_populates="harvests")
    sales: Mapped[list["Sale"]] = relationship(back_populates="harvest")
    order_items: Mapped[list["OrderItem"]] = relationship(back_populates="harvest")
    retail_sale_items: Mapped[list["RetailSaleItem"]] = relationship(back_populates="harvest")
    write_offs: Mapped[list["InventoryWriteOff"]] = relationship(back_populates="harvest")


class Cost(Base):
    __tablename__ = "costs"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    planting_id: Mapped[int | None] = mapped_column(ForeignKey("plantings.id", ondelete="SET NULL"), nullable=True, index=True)
    cost_date: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(40))
    amount_eur: Mapped[float] = mapped_column(Float)
    description: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="costs")
    bed: Mapped[Bed] = relationship(back_populates="costs")
    planting: Mapped[Planting | None] = relationship(back_populates="costs")


class Sale(Base):
    __tablename__ = "sales"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    harvest_id: Mapped[int] = mapped_column(ForeignKey("harvests.id", ondelete="RESTRICT"), index=True)
    sale_date: Mapped[date] = mapped_column(Date, index=True)
    quantity_kg: Mapped[float] = mapped_column(Float)
    price_per_kg_eur: Mapped[float] = mapped_column(Float)
    customer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="sales")
    harvest: Mapped[Harvest] = relationship(back_populates="sales")

    @property
    def revenue_eur(self) -> float:
        return round(self.quantity_kg * self.price_per_kg_eur, 2)


class InventoryWriteOff(Base):
    __tablename__ = "inventory_write_offs"
    __table_args__ = (
        UniqueConstraint(
            "farm_id", "client_event_id", "harvest_id",
            name="uq_write_off_farm_event_harvest",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    harvest_id: Mapped[int] = mapped_column(ForeignKey("harvests.id", ondelete="RESTRICT"), index=True)
    write_off_date: Mapped[date] = mapped_column(Date, index=True)
    quantity_kg: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(30), default="unsold")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="inventory_write_offs")
    harvest: Mapped[Harvest] = relationship(back_populates="write_offs")


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("farm_id", "name", name="uq_customer_farm_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="customers")
    orders: Mapped[list["Order"]] = relationship(back_populates="customer")
    profile: Mapped["CustomerProfile | None"] = relationship(back_populates="customer")
    retail_sales: Mapped[list["RetailSale"]] = relationship(back_populates="customer")


class CustomerProfile(Base):
    __tablename__ = "customer_profiles"

    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), primary_key=True
    )
    customer_type: Mapped[str] = mapped_column(String(20), default="consumer", index=True)
    tax_number: Mapped[str | None] = mapped_column(String(30), nullable=True)

    customer: Mapped[Customer] = relationship(back_populates="profile")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), index=True)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    delivery_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(30), default="confirmed", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="orders")
    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    payments: Mapped[list["OrderPayment"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    invoice: Mapped["Invoice | None"] = relationship(back_populates="order", uselist=False)

    @property
    def total_eur(self) -> float:
        return round(sum(item.line_total_eur for item in self.items), 2)


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    harvest_id: Mapped[int] = mapped_column(ForeignKey("harvests.id", ondelete="RESTRICT"), index=True)
    quantity_kg: Mapped[float] = mapped_column(Float)
    price_per_kg_eur: Mapped[float] = mapped_column(Float)

    order: Mapped[Order] = relationship(back_populates="items")
    harvest: Mapped[Harvest] = relationship(back_populates="order_items")

    @property
    def line_total_eur(self) -> float:
        return round(self.quantity_kg * self.price_per_kg_eur, 2)


class OrderPayment(Base):
    __tablename__ = "order_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), index=True
    )
    payment_date: Mapped[date] = mapped_column(Date, index=True)
    amount_eur: Mapped[float] = mapped_column(Float)
    payment_method: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="order_payments")
    order: Mapped[Order] = relationship(back_populates="payments")


class CropPlan(Base):
    expected_bed_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    dynamic_dtm_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dynamic_dtm_confidence: Mapped[str | None] = mapped_column(String(20), nullable=True)
    predicted_harvest_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    predicted_harvest_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    dynamic_dtm_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    dynamic_dtm_initial_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)

    __tablename__ = "crop_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="RESTRICT"), index=True)
    variety_id: Mapped[int] = mapped_column(ForeignKey("varieties.id", ondelete="RESTRICT"), index=True)
    planting_id: Mapped[int | None] = mapped_column(
        ForeignKey("plantings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    series_id: Mapped[str] = mapped_column(String(36), index=True)
    sowing_date: Mapped[date] = mapped_column(Date, index=True)
    transplant_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    expected_harvest_date: Mapped[date] = mapped_column(Date, index=True)
    expected_yield_kg: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(30), default="planned", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="crop_plans")
    bed: Mapped[Bed] = relationship(back_populates="crop_plans")
    crop: Mapped[Crop] = relationship()
    variety: Mapped[Variety] = relationship()
    planting: Mapped[Planting | None] = relationship()


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("farm_id", "name", name="uq_supplier_farm_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), index=True)
    tax_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="suppliers")
    purchase_orders: Mapped[list["PurchaseOrder"]] = relationship(
        back_populates="supplier"
    )


class SupplyItem(Base):
    __tablename__ = "supply_items"
    __table_args__ = (
        UniqueConstraint("farm_id", "name", name="uq_supply_item_farm_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    unit: Mapped[str] = mapped_column(String(20))
    stock_quantity: Mapped[float] = mapped_column(Float, default=0)
    reorder_level: Mapped[float] = mapped_column(Float, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="supply_items")
    purchase_order_items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="supply_item"
    )
    usages: Mapped[list["SupplyUsage"]] = relationship(back_populates="supply_item")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id", ondelete="RESTRICT"), index=True
    )
    order_date: Mapped[date] = mapped_column(Date, index=True)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="ordered", index=True)
    payment_method: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="purchase_orders")
    supplier: Mapped[Supplier] = relationship(back_populates="purchase_orders")
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order", cascade="all, delete-orphan"
    )
    payments: Mapped[list["SupplierPayment"]] = relationship(
        back_populates="purchase_order", cascade="all, delete-orphan"
    )

    @property
    def total_eur(self) -> float:
        return round(sum(item.line_total_eur for item in self.items), 2)


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True
    )
    supply_item_id: Mapped[int] = mapped_column(
        ForeignKey("supply_items.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[float] = mapped_column(Float)
    unit_price_eur: Mapped[float] = mapped_column(Float)

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    supply_item: Mapped[SupplyItem] = relationship(
        back_populates="purchase_order_items"
    )

    @property
    def line_total_eur(self) -> float:
        return round(self.quantity * self.unit_price_eur, 2)


class SupplyUsage(Base):
    __tablename__ = "supply_usages"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    supply_item_id: Mapped[int] = mapped_column(
        ForeignKey("supply_items.id", ondelete="RESTRICT"), index=True
    )
    bed_id: Mapped[int] = mapped_column(
        ForeignKey("beds.id", ondelete="RESTRICT"), index=True
    )
    planting_id: Mapped[int | None] = mapped_column(
        ForeignKey("plantings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[float] = mapped_column(Float)
    unit_cost_eur: Mapped[float] = mapped_column(Float)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="supply_usages")
    supply_item: Mapped[SupplyItem] = relationship(back_populates="usages")
    bed: Mapped[Bed] = relationship(back_populates="supply_usages")
    planting: Mapped[Planting | None] = relationship(back_populates="supply_usages")

    @property
    def total_cost_eur(self) -> float:
        return round(self.quantity * self.unit_cost_eur, 2)


class SupplierPayment(Base):
    __tablename__ = "supplier_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    purchase_order_id: Mapped[int] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True
    )
    payment_date: Mapped[date] = mapped_column(Date, index=True)
    amount_eur: Mapped[float] = mapped_column(Float)
    payment_method: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="supplier_payments")
    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="payments")


class FarmExpense(Base):
    __tablename__ = "farm_expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    expense_date: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    amount_eur: Mapped[float] = mapped_column(Float)
    payment_method: Mapped[str] = mapped_column(String(20))
    supplier: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    description: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="farm_expenses")


class Worker(Base):
    __tablename__ = "workers"
    __table_args__ = (
        UniqueConstraint("farm_id", "name", name="uq_worker_farm_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    hourly_rate_eur: Mapped[float] = mapped_column(Float, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="workers")
    labor_entries: Mapped[list["LaborEntry"]] = relationship(
        back_populates="worker"
    )


class LaborEntry(Base):
    __tablename__ = "labor_entries"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_labor_entry_task"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    worker_id: Mapped[int] = mapped_column(
        ForeignKey("workers.id", ondelete="RESTRICT"), index=True
    )
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bed_id: Mapped[int | None] = mapped_column(
        ForeignKey("beds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    planting_id: Mapped[int | None] = mapped_column(
        ForeignKey("plantings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    work_date: Mapped[date] = mapped_column(Date, index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    hourly_rate_eur: Mapped[float] = mapped_column(Float)
    description: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="labor_entries")
    worker: Mapped[Worker] = relationship(back_populates="labor_entries")
    task: Mapped["Task | None"] = relationship(back_populates="labor_entries")
    bed: Mapped[Bed | None] = relationship(back_populates="labor_entries")
    planting: Mapped[Planting | None] = relationship(back_populates="labor_entries")

    @property
    def hours(self) -> float:
        return round(self.duration_minutes / 60, 2)

    @property
    def total_cost_eur(self) -> float:
        return round(self.duration_minutes / 60 * self.hourly_rate_eur, 2)


class ProductPrice(Base):
    __tablename__ = "product_prices"
    __table_args__ = (
        UniqueConstraint(
            "farm_id", "crop_id", "quality", name="uq_product_price"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    crop_id: Mapped[int] = mapped_column(
        ForeignKey("crops.id", ondelete="RESTRICT"), index=True
    )
    quality: Mapped[str] = mapped_column(String(20))
    price_per_kg_eur: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    farm: Mapped[Farm] = relationship(back_populates="product_prices")
    crop: Mapped[Crop] = relationship(back_populates="product_prices")


class DayClose(Base):
    __tablename__ = "day_closes"
    __table_args__ = (
        UniqueConstraint("farm_id", "business_date", name="uq_day_close"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    business_date: Mapped[date] = mapped_column(Date, index=True)
    opening_cash_eur: Mapped[float] = mapped_column(Float)
    cash_in_eur: Mapped[float] = mapped_column(Float)
    cash_refund_eur: Mapped[float] = mapped_column(Float)
    card_in_eur: Mapped[float] = mapped_column(Float)
    card_refund_eur: Mapped[float] = mapped_column(Float)
    bank_transfer_in_eur: Mapped[float] = mapped_column(Float)
    bank_transfer_refund_eur: Mapped[float] = mapped_column(Float)
    total_inflow_eur: Mapped[float] = mapped_column(Float)
    total_refund_eur: Mapped[float] = mapped_column(Float)
    expected_cash_eur: Mapped[float] = mapped_column(Float)
    counted_cash_eur: Mapped[float] = mapped_column(Float)
    difference_eur: Mapped[float] = mapped_column(Float)
    retail_sale_count: Mapped[int] = mapped_column(Integer)
    payment_count: Mapped[int] = mapped_column(Integer)
    refund_count: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="day_closes")
    supplier_payment_snapshot: Mapped["DayCloseSupplierPaymentSnapshot | None"] = (
        relationship(
            back_populates="day_close",
            cascade="all, delete-orphan",
            uselist=False,
        )
    )
    farm_expense_snapshot: Mapped["DayCloseFarmExpenseSnapshot | None"] = (
        relationship(
            back_populates="day_close",
            cascade="all, delete-orphan",
            uselist=False,
        )
    )


class DayCloseSupplierPaymentSnapshot(Base):
    __tablename__ = "day_close_supplier_payment_snapshots"

    day_close_id: Mapped[int] = mapped_column(
        ForeignKey("day_closes.id", ondelete="CASCADE"), primary_key=True
    )
    cash_out_eur: Mapped[float] = mapped_column(Float, default=0)
    card_out_eur: Mapped[float] = mapped_column(Float, default=0)
    bank_transfer_out_eur: Mapped[float] = mapped_column(Float, default=0)
    payment_count: Mapped[int] = mapped_column(Integer, default=0)

    day_close: Mapped[DayClose] = relationship(
        back_populates="supplier_payment_snapshot"
    )


class DayCloseFarmExpenseSnapshot(Base):
    __tablename__ = "day_close_farm_expense_snapshots"

    day_close_id: Mapped[int] = mapped_column(
        ForeignKey("day_closes.id", ondelete="CASCADE"), primary_key=True
    )
    cash_out_eur: Mapped[float] = mapped_column(Float, default=0)
    card_out_eur: Mapped[float] = mapped_column(Float, default=0)
    bank_transfer_out_eur: Mapped[float] = mapped_column(Float, default=0)
    expense_count: Mapped[int] = mapped_column(Integer, default=0)

    day_close: Mapped[DayClose] = relationship(
        back_populates="farm_expense_snapshot"
    )


class SalesSettings(Base):
    __tablename__ = "sales_settings"

    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), primary_key=True
    )
    basic_agriculture_invoice_exemption: Mapped[bool] = mapped_column(Boolean, default=True)
    seller_name: Mapped[str] = mapped_column(String(160), default="GrowMaster kmetija")
    seller_tax_number: Mapped[str | None] = mapped_column(String(30), nullable=True)

    farm: Mapped[Farm] = relationship(back_populates="sales_settings")


class InvoiceProfile(Base):
    __tablename__ = "invoice_profiles"

    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), primary_key=True
    )
    seller_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    seller_iban: Mapped[str | None] = mapped_column(String(50), nullable=True)
    seller_registration_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    vat_note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    business_premise_code: Mapped[str] = mapped_column(String(20), default="GM")
    device_code: Mapped[str] = mapped_column(String(20), default="01")
    default_due_days: Mapped[int] = mapped_column(Integer, default=14)

    farm: Mapped[Farm] = relationship(back_populates="invoice_profile")


class DocumentSequence(Base):
    __tablename__ = "document_sequences"
    __table_args__ = (
        UniqueConstraint(
            "farm_id", "year", "document_type", name="uq_document_sequence"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    year: Mapped[int] = mapped_column(Integer)
    document_type: Mapped[str] = mapped_column(String(20))
    next_number: Mapped[int] = mapped_column(Integer, default=1)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    retail_sale_id: Mapped[int | None] = mapped_column(
        ForeignKey("retail_sales.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    number: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    issued_on: Mapped[date] = mapped_column(Date, index=True)
    supply_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="issued", index=True)
    payment_method: Mapped[str] = mapped_column(String(20))
    seller_name: Mapped[str] = mapped_column(String(160))
    seller_address: Mapped[str] = mapped_column(Text)
    seller_tax_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    seller_iban: Mapped[str | None] = mapped_column(String(50), nullable=True)
    seller_registration_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    vat_note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(160))
    customer_address: Mapped[str] = mapped_column(Text)
    customer_tax_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    total_eur: Mapped[float] = mapped_column(Float)
    fiscal_confirmation_required: Mapped[bool] = mapped_column(Boolean, default=False)
    eor: Mapped[str | None] = mapped_column(String(80), nullable=True)
    zoi: Mapped[str | None] = mapped_column(String(80), nullable=True)
    pdf_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="invoices")
    order: Mapped[Order | None] = relationship(back_populates="invoice")
    retail_sale: Mapped["RetailSale | None"] = relationship(back_populates="invoice")
    lines: Mapped[list["InvoiceLine"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.id"
    )
    credit_note: Mapped["CreditNote | None"] = relationship(
        back_populates="invoice", uselist=False
    )


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="kg")
    unit_price_eur: Mapped[float] = mapped_column(Float)
    line_total_eur: Mapped[float] = mapped_column(Float)

    invoice: Mapped[Invoice] = relationship(back_populates="lines")


class CreditNote(Base):
    __tablename__ = "credit_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), unique=True, index=True
    )
    number: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    issued_on: Mapped[date] = mapped_column(Date, index=True)
    reason: Mapped[str] = mapped_column(String(500))
    total_eur: Mapped[float] = mapped_column(Float)
    fiscal_confirmation_required: Mapped[bool] = mapped_column(Boolean, default=False)
    eor: Mapped[str | None] = mapped_column(String(80), nullable=True)
    zoi: Mapped[str | None] = mapped_column(String(80), nullable=True)
    pdf_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="credit_notes")
    invoice: Mapped[Invoice] = relationship(back_populates="credit_note")
    refunds: Mapped[list["Refund"]] = relationship(
        back_populates="credit_note", cascade="all, delete-orphan"
    )


class Refund(Base):
    __tablename__ = "refunds"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(
        ForeignKey("farms.id", ondelete="CASCADE"), index=True
    )
    credit_note_id: Mapped[int] = mapped_column(
        ForeignKey("credit_notes.id", ondelete="RESTRICT"), index=True
    )
    refund_date: Mapped[date] = mapped_column(Date, index=True)
    amount_eur: Mapped[float] = mapped_column(Float)
    payment_method: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="refunds")
    credit_note: Mapped[CreditNote] = relationship(back_populates="refunds")


class RetailSale(Base):
    __tablename__ = "retail_sales"
    __table_args__ = (UniqueConstraint("farm_id", "client_event_id", name="uq_retail_sale_farm_event"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sale_date: Mapped[date] = mapped_column(Date, index=True)
    payment_method: Mapped[str] = mapped_column(String(20), default="cash")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="retail_sales")
    customer: Mapped[Customer | None] = relationship(back_populates="retail_sales")
    items: Mapped[list["RetailSaleItem"]] = relationship(
        back_populates="retail_sale", cascade="all, delete-orphan"
    )
    invoice: Mapped["Invoice | None"] = relationship(
        back_populates="retail_sale", uselist=False
    )
    returns: Mapped[list["RetailReturn"]] = relationship(back_populates="retail_sale")

    @property
    def total_eur(self) -> float:
        return round(sum(item.line_total_eur for item in self.items), 2)


class RetailSaleItem(Base):
    __tablename__ = "retail_sale_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    retail_sale_id: Mapped[int] = mapped_column(
        ForeignKey("retail_sales.id", ondelete="CASCADE"), index=True
    )
    harvest_id: Mapped[int] = mapped_column(
        ForeignKey("harvests.id", ondelete="RESTRICT"), index=True
    )
    quantity_kg: Mapped[float] = mapped_column(Float)
    price_per_kg_eur: Mapped[float] = mapped_column(Float)
    sale_unit: Mapped[str] = mapped_column(String(30), default="kg")
    unit_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)

    retail_sale: Mapped[RetailSale] = relationship(back_populates="items")
    harvest: Mapped[Harvest] = relationship(back_populates="retail_sale_items")
    return_items: Mapped[list["RetailReturnItem"]] = relationship(back_populates="retail_sale_item")

    @property
    def line_total_eur(self) -> float:
        return round(self.quantity_kg * self.price_per_kg_eur, 2)


class ProductUnit(Base):
    __tablename__ = "product_units"
    __table_args__ = (UniqueConstraint("farm_id", "crop_id", "quality", "name", name="uq_product_unit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crops.id", ondelete="CASCADE"), index=True)
    quality: Mapped[str] = mapped_column(String(20), default="A")
    name: Mapped[str] = mapped_column(String(80))
    unit_type: Mapped[str] = mapped_column(String(20), default="package")
    weight_kg: Mapped[float] = mapped_column(Float)
    price_eur: Mapped[float] = mapped_column(Float)
    button_color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    crop: Mapped[Crop] = relationship()


class InventoryAdjustment(Base):
    __tablename__ = "inventory_adjustments"
    __table_args__ = (UniqueConstraint("farm_id", "client_event_id", name="uq_inventory_adjustment_event"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    harvest_id: Mapped[int] = mapped_column(ForeignKey("harvests.id", ondelete="RESTRICT"), index=True)
    adjustment_date: Mapped[date] = mapped_column(Date, index=True)
    expected_kg: Mapped[float] = mapped_column(Float)
    counted_kg: Mapped[float] = mapped_column(Float)
    difference_kg: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(40), default="stocktake")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    harvest: Mapped[Harvest] = relationship()


class RetailReturn(Base):
    __tablename__ = "retail_returns"
    __table_args__ = (
        UniqueConstraint("farm_id", "client_event_id", name="uq_retail_return_farm_event"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    retail_sale_id: Mapped[int] = mapped_column(ForeignKey("retail_sales.id", ondelete="RESTRICT"), index=True)
    return_date: Mapped[date] = mapped_column(Date, index=True)
    payment_method: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(30), default="customer_return")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_event_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="retail_returns")
    retail_sale: Mapped[RetailSale] = relationship(back_populates="returns")
    items: Mapped[list["RetailReturnItem"]] = relationship(
        back_populates="retail_return", cascade="all, delete-orphan"
    )

    @property
    def total_eur(self) -> float:
        return round(sum(item.line_total_eur for item in self.items), 2)


class RetailReturnItem(Base):
    __tablename__ = "retail_return_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    retail_return_id: Mapped[int] = mapped_column(ForeignKey("retail_returns.id", ondelete="CASCADE"), index=True)
    retail_sale_item_id: Mapped[int] = mapped_column(ForeignKey("retail_sale_items.id", ondelete="RESTRICT"), index=True)
    quantity_kg: Mapped[float] = mapped_column(Float)
    return_to_stock: Mapped[bool] = mapped_column(Boolean, default=True)

    retail_return: Mapped[RetailReturn] = relationship(back_populates="items")
    retail_sale_item: Mapped[RetailSaleItem] = relationship(back_populates="return_items")

    @property
    def line_total_eur(self) -> float:
        return round(self.quantity_kg * self.retail_sale_item.price_per_kg_eur, 2)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int | None] = mapped_column(
        ForeignKey("beds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    planting_id: Mapped[int | None] = mapped_column(
        ForeignKey("plantings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(160))
    task_type: Mapped[str] = mapped_column(String(50), default="general")
    due_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(30), default="planned", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quantity_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    farm: Mapped[Farm] = relationship(back_populates="tasks")
    bed: Mapped[Bed | None] = relationship(back_populates="tasks")
    planting: Mapped[Planting | None] = relationship(back_populates="tasks")
    labor_entries: Mapped[list[LaborEntry]] = relationship(back_populates="task")


class AdminCredential(Base):
    __tablename__ = "admin_credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[bytes] = mapped_column(LargeBinary)
    password_salt: Mapped[bytes] = mapped_column(LargeBinary)
    password_algorithm: Mapped[str] = mapped_column(String(40), default="scrypt-v1")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    credential_id: Mapped[int] = mapped_column(
        ForeignKey("admin_credentials.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class FertilizationSoilTest(Base):
    __tablename__ = "fertilization_soil_tests"
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    sampled_on: Mapped[date] = mapped_column(Date)
    parameters: Mapped[str] = mapped_column(Text)


class FertilizationPlan(Base):
    __tablename__ = "fertilization_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    planting_id: Mapped[int] = mapped_column(ForeignKey("plantings.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    parameters: Mapped[str] = mapped_column(Text)
    context: Mapped[str] = mapped_column(Text)
    reviewer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class FertilizationApplication(Base):
    __tablename__ = "fertilization_applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id", ondelete="CASCADE"), index=True)
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id", ondelete="RESTRICT"), index=True)
    planting_id: Mapped[int | None] = mapped_column(ForeignKey("plantings.id", ondelete="RESTRICT"), nullable=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("fertilization_plans.id", ondelete="RESTRICT"), nullable=True, unique=True)
    applied_on: Mapped[date] = mapped_column(Date)
    parameters: Mapped[str] = mapped_column(Text)
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
